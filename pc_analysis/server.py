"""BirdNET V3 batch inference service for an allowlisted local network."""
import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import threading
import time
import zipfile
import ipaddress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_SHA = 'ae9c42ae50e39f4d70fb1e5a90549456f8357a183450b60afb88d3f1061f8928'
LABELS_SHA = '88d976477fac81127ac8ac4c215c37749d0a6537944112ea606d321317cb7640'
MAX_BODY = 256 * 1024**2


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Engine:
    protocol_identity = (MODEL_SHA, LABELS_SHA)

    def analyze(self, data, overlap, top_k):
        import soundfile as sf
        import soxr
        np = self.np
        # Match archive_analysis.decode_archive -> float32 WAV reading on Pi.
        audio, rate = sf.read(io.BytesIO(data), dtype='int16', always_2d=True)
        if not len(audio) or len(audio) / rate > 120:
            raise ValueError('Empty recording or duration above 120 seconds')
        signal = audio.astype('float32') / np.float32(32768.)
        if signal.shape[1] == 2:
            signal = np.add(signal[:, 0], signal[:, 1]) * np.float32(.5)
        elif signal.shape[1] == 1:
            signal = signal[:, 0]
        else:
            signal = signal.mean(axis=1)
        if rate != 32000:
            length = int(np.ceil(len(signal) * 32000 / rate))
            signal = soxr.resample(signal, rate, 32000, quality='HQ')
            signal = signal[:length] if len(signal) >= length else np.pad(signal, (0, length - len(signal)))
        chunks = []
        for offset in range(0, len(signal), int((3. - overlap) * 32000)):
            chunk = signal[offset:offset + 96000]
            if len(chunk) < 48000:
                break
            if len(chunk) < 96000:
                chunk = np.pad(chunk, (0, 96000 - len(chunk)))
            chunks.append(chunk)
        return {'predictions': self.predict_many(chunks, top_k), 'duration': len(audio) / rate}

    def batch(self, body):
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            if len(archive.infolist()) > 101 or sum(i.file_size for i in archive.infolist()) > MAX_BODY:
                raise ValueError('Batch exceeds limits')
            if len(set(archive.namelist())) != len(archive.namelist()):
                raise ValueError('Duplicate ZIP member')
            request = json.loads(archive.read('manifest.json'))
            model_sha, labels_sha = self.protocol_identity
            if request.get('schema') != 1 or request.get('model_sha256') != model_sha or request.get('labels_sha256') != labels_sha:
                raise ValueError('Incompatible protocol/model/labels')
            overlap = float(request['overlap']); top_k = int(request['top_k'])
            items = request['items']
            if not math.isfinite(overlap) or not 0 <= overlap < 3 or not 1 <= top_k <= len(self.labels) or not 1 <= len(items) <= 100:
                raise ValueError('Invalid batch parameters')
            if set(archive.namelist()) != {'manifest.json'} | {r['member'] for r in items} or len({r['member'] for r in items}) != len(items):
                raise ValueError('Manifest/member mismatch')
            results = []
            with self.lock:
                for item in items:
                    data = archive.read(item['member'])
                    sha = digest(data)
                    if len(data) > 16 * 1024**2 or sha != item['sha256'] or len(data) != item['size']:
                        raise ValueError('Source checksum/size mismatch')
                    cache_key = digest(json.dumps([1, self.cache_identity, labels_sha, sha, overlap, top_k]).encode())
                    path = self.cache / (cache_key + '.json')
                    began = time.monotonic()
                    try:
                        if path.exists():
                            result = json.loads(path.read_text(encoding='utf-8')); self.hits += 1
                        else:
                            result = self.analyze(data, overlap, top_k)
                            temp = path.with_suffix('.tmp')
                            temp.write_text(json.dumps(result, allow_nan=False), encoding='utf-8')
                            os.replace(temp, path)
                            self.files += 1
                        results.append(dict(result, member=item['member'], sha256=sha, seconds=time.monotonic()-began))
                    except (ValueError, RuntimeError) as error:
                        results.append({'member':item['member'], 'sha256':sha, 'error':str(error)[:500]})
            return {'schema':1, 'model_sha256':model_sha, 'labels_sha256':labels_sha,
                    'backend':self.backend, 'items':results}


def serve(engine, port, bind='127.0.0.1', allowed_clients=None, addresses=None):
    addresses=set(addresses or [])|{'127.0.0.1'}
    allowed=set(allowed_clients or [])|addresses
    for address in allowed:ipaddress.IPv4Address(address)
    if bind!='127.0.0.1' and not allowed_clients:raise ValueError('LAN binding requires an explicit device allowlist')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print(json.dumps({'event':'http','message':fmt % args}), flush=True)

        def send(self, code, body):
            data=json.dumps(body, allow_nan=False).encode()
            self.send_response(code); self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)

        def do_GET(self):
            if self.client_address[0] not in allowed:return self.send(403,{'error':'Device is not allowed'})
            if self.path == '/v1/labels' and hasattr(engine, 'remote_labels'):
                self.send_response(200)
                self.send_header('Content-Type', 'text/csv; charset=utf-8')
                self.send_header('Content-Length', str(len(engine.remote_labels)))
                self.end_headers()
                self.wfile.write(engine.remote_labels)
                return
            if self.path != '/health':return self.send(404, {'error':'Not found'})
            model_sha, labels_sha = engine.protocol_identity
            self.send(200, {'ready':True,'model_sha256':model_sha,'labels_sha256':labels_sha,
                            'backend':engine.backend,
                            'addresses':sorted(addresses),
                            'threads':engine.threads,'analyzed_files':engine.files,'cache_hits':engine.hits})

        def do_POST(self):
            if self.client_address[0] not in allowed:return self.send(403,{'error':'Device is not allowed'})
            if self.path != '/v1/analyze':return self.send(404, {'error':'Not found'})
            self.connection.settimeout(600)
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0 < size <= MAX_BODY:return self.send(413, {'error':'Batch exceeds limits'})
                body=self.rfile.read(size)
                if len(body)!=size:raise ValueError('Incomplete request')
                self.send(200, engine.batch(body))
            except (ValueError, KeyError, zipfile.BadZipFile) as error:
                self.send(400, {'error':str(error)[:500]})
            except (BrokenPipeError, ConnectionResetError):pass
            except Exception as error:
                print(json.dumps({'event':'error','type':type(error).__name__}),flush=True)
                self.send(500, {'error':'Analysis service error; retry batch'})
    server=ThreadingHTTPServer((bind,port),Handler)
    print(json.dumps({'event':'ready','bind':bind,'port':port,'allowed_clients':sorted(allowed)}),flush=True)
    server.serve_forever()


if __name__ == '__main__':
    from gpu import ONNXEngine

    parser=argparse.ArgumentParser()
    parser.add_argument('--model',required=True);parser.add_argument('--labels',required=True)
    parser.add_argument('--cache',required=True);parser.add_argument('--threads',type=int,default=4)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--bind',default='127.0.0.1');parser.add_argument('--allow-client',action='append',default=[])
    parser.add_argument('--advertise-ip',action='append',default=[])
    args=parser.parse_args()
    if not 1 <= args.threads <= 16:parser.error('threads must be 1..16')
    serve(ONNXEngine(args.model,args.labels,args.cache,args.threads, backend='cpu'),args.port,args.bind,args.allow_client,args.advertise_ip)

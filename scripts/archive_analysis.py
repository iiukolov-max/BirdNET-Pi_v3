"""Manual analysis of a snapshot of completed archive recordings."""
from contextlib import closing
import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import shutil
import hashlib
from archive_recording import PATTERN
from utils.helpers import get_settings, get_wav_files, BASE_PATH, DB_PATH
from utils.file_failures import InvalidRecording, failures, fingerprint, preserve_failure
from utils.database import connect as connect_database
from recording_capacity import capacity

BASE=Path(BASE_PATH)
STATE=BASE/'.archive-analysis.json'


def archive_entries():
    root=Path(get_settings()['RECS_DIR'])/'Archive'
    if root.is_symlink() or not (root/'.birdnet-archive').is_file():return []
    with os.scandir(root) as entries:
        return sorted((entry for entry in entries if PATTERN.fullmatch(entry.name)
                       and entry.is_file(follow_symlinks=False)), key=lambda entry:entry.name)


def files():
    return [Path(entry.path) for entry in archive_entries()]


def key(path):
    s=path.stat()
    return (path.name,s.st_size,s.st_mtime_ns)


def completed():
    with sqlite3.connect('file:'+DB_PATH+'?mode=ro',uri=True,timeout=10) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='archive_processed'").fetchone():return set()
        return set(db.execute('SELECT name,size,mtime FROM archive_processed'))


def pending():
    done=completed();result=[];retained=failures()
    entries=archive_entries()
    # The guarded archive contains regular files only. Resolve its parent once,
    # preserving the failure ledger fingerprint without resolving every file.
    parent=str(Path(entries[0].path).parent.resolve()) if entries and retained else None
    for entry in entries:
        try:
            info=entry.stat(follow_symlinks=False)
            if (entry.name,info.st_size,info.st_mtime_ns) in done:continue
            if retained:
                identity=f'{os.path.join(parent,entry.name)}\0{info.st_size}\0{info.st_mtime_ns}'
                if hashlib.sha256(identity.encode()).hexdigest() in retained:continue
            result.append(Path(entry.path))
        except FileNotFoundError:pass
    return result


def pending_windows(paths, today=None):
    today = today or dt.date.today()
    week = today - dt.timedelta(days=6)
    month = today - dt.timedelta(days=29)
    weekly = monthly = 0
    for path in paths:
        day, separator, _ = path.name.partition('-birdnet-')
        if not separator or len(day) != 10:
            continue
        try:
            recorded = dt.date.fromisoformat(day)
        except ValueError:
            continue
        if month <= recorded <= today:
            monthly += 1
            weekly += recorded >= week
    return {'pending_week': weekly, 'pending_month': monthly}


def normal_pending_windows(settings):
    if not (Path(settings['RECS_DIR']) / 'StreamData').is_dir():
        return pending_windows(())
    retained = failures()
    waiting = []
    with closing(sqlite3.connect(Path(DB_PATH).as_uri() + '?mode=ro', uri=True, timeout=10)) as db:
        has_ledger = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='normal_processed'").fetchone()
        for name in get_wav_files():
            path = Path(name)
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                info = path.stat()
                if not info.st_size or (retained and fingerprint(path) in retained):
                    continue
            except FileNotFoundError:
                continue
            identity = (os.path.abspath(path), info.st_size, info.st_mtime_ns)
            if has_ledger and db.execute('SELECT 1 FROM normal_processed WHERE name=? AND size=? AND mtime=?', identity).fetchone():
                continue
            waiting.append(path)
    return pending_windows(waiting)


def publish(state):
    tmp=STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(state));os.replace(tmp,STATE)


def recent_rate(started, now):
    # Completion timestamps already survive worker retries and status polling.
    window_start = max(started, now - 300)
    with closing(sqlite3.connect(Path(DB_PATH).as_uri() + '?mode=ro', uri=True, timeout=10)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='archive_processed'").fetchone():
            return None
        count, first = db.execute(
            'SELECT COUNT(*), MIN(processed) FROM archive_processed WHERE processed BETWEEN ? AND ?',
            (window_start, now),
        ).fetchone()
    # Treat the first completion as the baseline, especially after a long pause.
    if count < 2 or now - first < 30:
        return None
    return 60 * (count - 1) / (now - first)


def status():
    try:state=json.loads(STATE.read_text())
    except (FileNotFoundError,ValueError):state={}
    active=False
    pid=state.get('pid',0)
    if pid>1:
        try:active=b'archive_analysis.py' in Path('/proc/'+str(pid)+'/cmdline').read_bytes()
        except FileNotFoundError:pass
    if state.get('status') in ('loading','running') and not active:state['status']='interrupted'
    state['active']=active
    try:
        pause=json.loads(Path('/run/birdnet-archive-recording-pause.json').read_text())
        state['recording_paused']=bool(pause.get('resume'))
        if pause and not active:
            # The hook can precede the new worker; persisted counters belong
            # to the previous invocation and must not produce a new ETA.
            state={key:value for key,value in state.items() if key=='recording_paused'}
            state['active']=active=True
            state['status']='loading'
    except (FileNotFoundError,ValueError):
        state['recording_paused']=False
    waiting=pending()
    state['pending']=len(waiting)
    state.update(pending_windows(waiting))
    retained=failures()
    state['retained_failures']=len(retained)
    state['quarantined']=sum(bool(row.get('quarantined')) for row in retained.values())
    snapshot=set(state.pop('snapshot',[]))
    state['new_pending']=sum(p.name not in snapshot for p in waiting) if active and snapshot else 0
    count=state.get('processed',0);total=state.get('total',0)
    now = time.time()
    started = state.get('started', now)
    state['elapsed_seconds'] = max(0, now - started)
    rate = recent_rate(started, now) if active and state.get('status') == 'running' and count else None
    state['files_per_minute'] = rate
    remaining=max(0,total-count-state.get('failed',0)-state.get('missing',0))
    state['job_remaining']=remaining
    eta = 60 * remaining / rate if rate else None
    state['eta_seconds']=eta
    state['expected_finish']=dt.datetime.fromtimestamp(now+eta).astimezone().isoformat() if eta is not None else None
    conf=get_settings();disk=shutil.disk_usage(conf['RECS_DIR'])
    try:
        rate=json.loads((BASE/'.archive-rate.json').read_text())
    except (FileNotFoundError,ValueError):rate={}
    state['storage']=capacity(conf,disk,rate)
    return state


def decode_archive(source, wav):
    """Decode in process to avoid evicting the acoustic model for each file."""
    import soundfile as sf
    try:
        source.seek(0)
        audio, rate = sf.read(source, dtype='int16', always_2d=True)
        if not len(audio):
            raise ValueError('Empty archive recording')
        sf.write(str(wav), audio, rate, subtype='PCM_16')
    except (RuntimeError, ValueError):
        # Preserve support for inputs that the installed libsndfile cannot read.
        source.seek(0)
        try:
            subprocess.run(['ffmpeg','-v','error','-nostdin','-i','pipe:0',
                            '-c:a','pcm_s16le','-y',str(wav)],
                           stdin=source,check=True,timeout=120,capture_output=True)
        except subprocess.CalledProcessError as error:
            message=(error.stderr or b'').decode('utf-8',errors='replace')
            if 'Invalid data found when processing input' in message or 'End of file' in message:
                raise InvalidRecording('Archive cannot be decoded: '+message[-1000:]) from error
            raise


def worker():
    if get_settings().get('ANALYSIS_BACKEND','local')=='remote':
        from archive_remote import worker as remote_worker
        return remote_worker()
    if get_settings().get('OPERATION_MODE','normal')!='archive':raise RuntimeError('Archive mode required')
    import fcntl
    import signal
    def interrupted(signum,frame):raise InterruptedError('Archive analysis stopped')
    signal.signal(signal.SIGTERM,interrupted)
    lock=(BASE/'.analysis-instance.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    queue=pending()
    state=dict(status='loading',pid=os.getpid(),started=time.time(),processed=0,failed=0,missing=0,total=len(queue),processing_seconds=0,snapshot=[p.name for p in queue])
    publish(state)
    if not queue:state['status']='done';publish(state);return
    from utils.analysis import load_global_model,run_analysis
    from utils.classes import ParseFileName
    from utils.reporting import extract_detection
    from archive_retention import record_result,record_failure
    try:
        load_global_model()
        state['status']='running';publish(state)
        for path in queue:
            began=time.time();state.update(current=path.name,current_started=began);publish(state)
            try:
                # Open before cleanup can unlink it; decode from this descriptor into RAM.
                with path.open('rb') as source:
                    info=os.fstat(source.fileno())
                    fingerprint=(path.name,info.st_size,info.st_mtime_ns)
                    with tempfile.TemporaryDirectory(prefix='birdnet-archive-') as folder:
                        wav=Path(folder)/(path.stem+'.wav')
                        decode_archive(source, wav)
                        parsed=ParseFileName(str(wav));parsed.original_recording=str(path)
                        detections=run_analysis(parsed)
                        for d in detections:d.file_name_extr=extract_detection(parsed,d)
                        conf=get_settings()
                        db=connect_database(DB_PATH,timeout=30)
                        try:
                          with db:
                            db.execute('CREATE TABLE IF NOT EXISTS archive_processed (name TEXT,size INTEGER,mtime INTEGER,processed REAL,PRIMARY KEY(name,size,mtime))')
                            if not db.execute('SELECT 1 FROM archive_processed WHERE name=? AND size=? AND mtime=?',fingerprint).fetchone():
                                for d in detections:
                                    db.execute('INSERT INTO detections (Date,Time,Sci_Name,Com_Name,Confidence,Lat,Lon,Cutoff,Week,Sens,Overlap,File_Name) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',(d.date,d.time,d.scientific_name,d.common_name,d.confidence,conf['LATITUDE'],conf['LONGITUDE'],conf['CONFIDENCE'],str(d.week),conf['SENSITIVITY'],conf['OVERLAP'],os.path.basename(d.file_name_extr)))
                                db.execute('INSERT INTO archive_processed VALUES (?,?,?,?)',(*fingerprint,time.time()))
                                record_result(db,fingerprint,len(detections),backend='local',seconds=time.time()-began)
                        finally:db.close()
                try:
                    if key(path)==fingerprint:path.unlink()
                except FileNotFoundError:pass
                state['processed']+=1
                state['processing_seconds']+=time.time()-began
                print(json.dumps({'event':'archive_analyzed','file':path.name,'detections':len(detections),'seconds':time.time()-began}),flush=True)
            except InterruptedError:
                raise
            except FileNotFoundError:
                state['missing']+=1
            except Exception as error:
                record_failure(path,DB_PATH,error,'local',time.time()-began)
                preserve_failure(path,error,quarantine=isinstance(error,InvalidRecording))
                state['failed']+=1;state['last_error']=str(error)
                print(json.dumps({'file':path.name,'error':str(error)}),flush=True)
            publish(state)
        state['status']='done' if not state['failed'] else 'done_with_errors'
    except InterruptedError as error:
        state['status']='interrupted';state['last_error']=str(error)
        print(json.dumps({'event':'archive_analysis_stopped','processed':state['processed']}),flush=True)
    except BaseException as error:
        state['status']='interrupted';state['last_error']=str(error);raise
    finally:
        state['finished']=time.time();state['current']=None;publish(state)


if __name__=='__main__':
    if sys.argv[1:] == ['status']:
        settings = get_settings()
        print(json.dumps(status() if settings.get('OPERATION_MODE', 'normal') == 'archive'
                         else normal_pending_windows(settings)))
    elif sys.argv[1:]==['worker']:worker()
    else:raise SystemExit('Expected status or worker')

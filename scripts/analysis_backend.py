"""Validated local/remote analysis selection shared by Settings and workers."""
import ipaddress,json,urllib.request
from utils.v3_taxonomy import GLOBAL_12K

V3 = GLOBAL_12K
MODEL_SHA = 'ae9c42ae50e39f4d70fb1e5a90549456f8357a183450b60afb88d3f1061f8928'
LABELS_SHA = '88d976477fac81127ac8ac4c215c37749d0a6537944112ea606d321317cb7640'
KEYS={'ANALYSIS_BACKEND','REMOTE_ANALYSIS_IP','REMOTE_ANALYSIS_BATCH'}
NETWORKS=[ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')]
_endpoints={}

def clean(value):return str(value).strip().strip('"')

def private_ip(value):
    ip=ipaddress.ip_address(clean(value))
    if ip.version!=4 or not any(ip in net for net in NETWORKS):raise ValueError('Enter a private LAN IPv4 address for the analysis computer')
    return str(ip)

def validate_settings(config):
    mode=clean(config.get('ANALYSIS_BACKEND','local'))
    if mode not in ('local','remote'):raise ValueError('Unknown analysis backend')
    batch=int(clean(config.get('REMOTE_ANALYSIS_BATCH','10')))
    if not 1<=batch<=100:raise ValueError('Remote batch size must be 1..100')
    host=clean(config.get('REMOTE_ANALYSIS_IP',''))
    if mode=='remote':
        private_ip(host)
    return mode,host,batch


def validate(config,check=False):
    mode,host,batch=validate_settings(config)
    if mode=='remote':
        model = clean(config.get('MODEL', ''))
        if model != V3:
            raise ValueError('Remote computer analysis currently requires BirdNET V3')
        if check:endpoint(config,refresh=True)
    return mode,host,batch

def health(url):
    with urllib.request.urlopen(url+'/health',timeout=3) as response:data=json.load(response)
    if not data.get('ready') or data.get('model_sha256')!=MODEL_SHA or data.get('labels_sha256')!=LABELS_SHA:
        raise ValueError('Remote service is not ready or uses a different BirdNET model')
    return data

def endpoint(config,refresh=False):
    host=private_ip(config.get('REMOTE_ANALYSIS_IP',''))
    if not refresh and host in _endpoints:return _endpoints[host]
    _endpoints.pop(host,None)
    direct='http://'+host+':8766'
    try:health(direct);_endpoints[host]=direct;return direct
    except (OSError,ValueError) as error: direct_error = error
    # Existing installations may retain an authenticated reverse SSH tunnel.
    # Never use a tunnel to a different computer than the configured LAN IP.
    try:
        forwarded='http://127.0.0.1:8766';data=health(forwarded)
        if host in data.get('addresses',[]):_endpoints[host]=forwarded;return forwarded
    except (OSError,ValueError):pass
    raise OSError('Analysis computer '+host+':8766 could not be used: '+str(direct_error)) from direct_error

def forget(config):_endpoints.pop(clean(config.get('REMOTE_ANALYSIS_IP','')),None)

"""Integration enrolment config and authenticated HTTP client."""
import os,sys,json,urllib.request,urllib.parse,tempfile
from device_vault import seal,unseal
from pathlib import Path
HOME=Path(os.getenv('LOCALAPPDATA',str(Path.home()/'.local/share')))/'AIReceipt'
CONFIG=HOME/'device.json'
def load():
    data=json.loads(CONFIG.read_text(encoding='utf-8'))
    if 'token_dpapi' in data:
        if sys.platform!='win32':raise ValueError('Device pairing belongs to a Windows user; pair this device')
        data['token']=unseal(data.pop('token_dpapi'))
    elif sys.platform=='win32' and data.get('token'):
        save(data) # migrate previously stored plaintext credential on first load
    return data

def save(d):
    data=dict(d)
    if sys.platform=='win32' and data.get('token'):
        data['token_dpapi']=seal(data.pop('token'))
    HOME.mkdir(parents=True,exist_ok=True,mode=0o700)
    fd,tmp=tempfile.mkstemp(dir=HOME,prefix='device-',suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(data,f)
        os.replace(tmp,CONFIG)
        try:CONFIG.chmod(0o600)
        except OSError:pass
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def validate_url(url):
    p=urllib.parse.urlsplit(url)
    if p.username or p.password or p.query or p.fragment or p.path not in ('','/'): raise ValueError('Enter only the server origin')
    if p.scheme!='https' and not (p.scheme=='http' and p.hostname in ('localhost','127.0.0.1','::1')): raise ValueError('Use HTTPS for a hosted server')
    if not p.hostname: raise ValueError('Invalid server URL')
    return url.rstrip('/')
def request(path,data=None,config=None,timeout=5,method=None):
    config=config or load(); url=validate_url(config['url']); headers={'Content-Type':'application/json'}
    if config.get('token'): headers['Authorization']='Bearer '+config['token']
    req=urllib.request.Request(url+path,data=json.dumps(data).encode() if data is not None else None,headers=headers,method=method)
    # Never follow redirects with device credentials.
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*a,**k): return None
    with urllib.request.build_opener(NoRedirect()).open(req,timeout=timeout) as r: return json.load(r)

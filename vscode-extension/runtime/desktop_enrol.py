"""Fresh, reusable browser approval with clear errors and no credential logging."""
import base64,hashlib,secrets,socket,time,urllib.error,urllib.parse,json
from client import request,validate_url

def proof(v):return base64.urlsafe_b64encode(hashlib.sha256(v.encode('ascii')).digest()).decode().rstrip('=')

def friendly(error):
    if isinstance(error,urllib.error.HTTPError):
        try:
            body=json.loads(error.read(8192));detail=body.get('detail')
            if isinstance(detail,str) and len(detail)<400:return f'HTTP {error.code}: {detail}'
        except Exception:pass
        return f'HTTP {error.code}. Check the dashboard and try again.'
    if isinstance(error,(urllib.error.URLError,TimeoutError,ConnectionError)):
        return 'Cannot reach AI Receipt. Check the dashboard address and that the server is running.'
    if isinstance(error,(ValueError,FileNotFoundError,PermissionError,OSError)):
        return str(error)[:300]
    return 'Setup failed ('+type(error).__name__+'). Check settings and retry.'

def enrol(url,open_browser,notify,cancel):
    url=validate_url(url.strip());verifier=secrets.token_urlsafe(48);challenge=proof(verifier);cfg={'url':url}
    r=request('/api/desktop/start',{'challenge':challenge,'label':socket.gethostname()[:100]},cfg,timeout=10)
    link=url+'/#'+urllib.parse.urlencode({'desktop':r['id'],'proof':r['browser_proof']})
    notify(challenge[:8],link);open_browser(link)
    deadline=time.monotonic()+900;interval=max(3,min(15,int(r.get('interval',3))))
    while time.monotonic()<deadline and not cancel.is_set():
        try:
            result=request('/api/desktop/'+r['id']+'/exchange',{'verifier':verifier},cfg,timeout=10)
        except urllib.error.HTTPError as e:
            if e.code==429:interval=min(30,interval+5)
            else:raise
        except (urllib.error.URLError,TimeoutError):interval=min(30,interval+3)
        else:
            if result.get('state')=='paired':
                config={'url':url,'token':result['token']}
                me=request('/api/me',config=config,timeout=10)
                if me.get('session_kind')!='device':raise ValueError('Device access was not granted.')
                return dict(config,user=me)
        cancel.wait(interval)
    if cancel.is_set():raise ValueError('Connection cancelled. Click Connect to try again.')
    raise ValueError('Connection expired. Click Connect to start a fresh request.')

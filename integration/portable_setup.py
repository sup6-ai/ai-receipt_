"""One-time installer for installed AI tools. Browser approval, no manual code.
No VS Code extension required. Run as the developer, never as administrator.
"""
import argparse,base64,hashlib,json,os,secrets,shutil,socket,subprocess,sys,time,urllib.error,urllib.request
from pathlib import Path
from client import CONFIG,HOME,load,save,request,validate_url
from portable_platforms import REVIEW_EVENTS,review_path,PLATFORMS,detected,vscode_settings,configure_vscode,configure_gemini,configure_advice,restore,atomic
from local_agents import discover,files
from install_hooks import install

RUNTIME=HOME/'portable-runtime'

def yes(prompt):return input(prompt+' [y/N] ').strip().lower()=='y'
def proof(v):return base64.urlsafe_b64encode(hashlib.sha256(v.encode('ascii')).digest()).decode().rstrip('=')
def enrol(ticket):
    url=validate_url(ticket['server']);rid=ticket['id']
    if not yes('Connect to '+url+'? Verify this is your AI Receipt dashboard'):raise ValueError('Cancelled')
    verifier=secrets.token_urlsafe(48);challenge=proof(verifier);cfg={'url':url}
    request('/api/connect/'+rid+'/claim',{'ticket':ticket['ticket'],'challenge':challenge,'label':socket.gethostname()[:100]},cfg,timeout=10)
    print('Approve this device in the ORIGINAL dashboard tab. Verification:',challenge[:8],flush=True)
    deadline=min(time.time()+300,ticket['expires'])
    while time.time()<deadline:
        res=request('/api/connect/'+rid+'/exchange',{'verifier':verifier},cfg,timeout=10)
        if res.get('state')=='paired':return rid,url,res['token']
        time.sleep(2)
    raise ValueError('Connection expired. Download a new setup package.')

def startup_path():
    if sys.platform!='win32':return None
    return Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/Startup/AI-Receipt-Helper.cmd'

def start_helper(cfg,autostart=False):
    if not cfg.get('portable_active'):raise ValueError('Portable setup not active')
    script=RUNTIME/'portable_worker.py'
    if sys.platform=='win32':
        exe=Path(sys.executable).with_name('pythonw.exe')
        if not exe.is_file():exe=Path(sys.executable)
        if any(x in str(exe)+str(script) for x in '%!\r\n'):raise ValueError('Unsupported runtime path')
        if autostart:
            p=startup_path();atomic(p,('@echo off\r\nstart "" "'+str(exe)+'" "'+str(script)+'"\r\n').encode())
        subprocess.Popen([str(exe),str(script)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS)
    else:
        if autostart:print('Automatic login startup is not configured on this operating system.')
        subprocess.Popen([sys.executable,str(script)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    for _ in range(25):
        try:
            with urllib.request.urlopen(base+'/health',timeout=.5) as r:
                if json.load(r).get('relay')=='ai-receipt':return
        except Exception:time.sleep(.2)
    raise ValueError('Local telemetry helper failed to start. Check port and runtime.')

def configure(cfg):
    from extension_bridge import reserve_port
    print('\nAvailable AI tool adapters (detected means installed files or CLI found, not live connection):')
    for i,(key,item) in enumerate(detected().items(),1):print(f"{i}. {item['label']} — {item['description']} — {'detected' if item['detected'] else 'not detected'}")
    keys=list(PLATFORMS);chosen=input('Select tools by number, separated by commas: ').strip()
    selection=list(dict.fromkeys(keys[int(n.strip())-1] for n in chosen.split(',') if n.strip().isdigit() and 1<=int(n.strip())<=len(keys)))
    if not selection:raise ValueError('No tools selected')
    cfg.update(portable_active=True,portable_readers=[],portable_advice=[],portable_since=time.time(),portable_settings=[],relay_port=reserve_port(),relay_key=secrets.token_urlsafe(32))
    cfg['private_reuse_enabled'] = cfg['cache_enabled'] = yes('Reuse private answers and save eligible Codex and VS Code replies on your AI Receipt server?')
    cfg['auto_cache'] = cfg['cache_policy_v2'] = bool(cfg['cache_enabled'] and set(selection).intersection({'codex','vscode'}))
    cfg['repo_index']=yes('Allow local Git repository indexing for connected tools?')
    cfg['routing_consent']=yes('Allow eligible non-sensitive prompts to be sent to the backend for model recommendation?')
    cfg['semantic']=False
    cfg['compression_consent'] = yes('Allow temporary server processing of prompt text for compression?')
    cfg['matching_consent'] = yes('Allow organisation prompt matching and temporary server-side semantic processing?')
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    for key in selection:
        if key in ('copilot','claude','codex','cursor'):
            if yes('Allow AI Receipt to read '+PLATFORMS[key][0]+' local logs and send only usage/tool metadata from now on?'):
                cfg['portable_readers'].append(key)
                if key=='cursor':
                    roots,pattern,_=discover()['cursor'];cfg['cursor_baseline']=[hashlib.sha256(str(p.resolve()).encode()).hexdigest() for p in files(roots,pattern)]
        if key=='vscode':
            path=vscode_settings();print('VS Code user settings:',path)
            if yes('Back up and configure telemetry in this file? Existing telemetry destination will be replaced; JSONC comments are preserved only in the backup'):
                r=configure_vscode(path,base)
                if r:cfg['portable_settings'].append(r)
                save(cfg)
            workspace=input('Trusted workspace folder (leave empty for telemetry only): ').strip().strip('"')
            if workspace and yes('Install executable AI Receipt hooks in this trusted workspace?'):
                mode=input('Actual Copilot harness: legacy / transform / observe: ').strip().lower()
                if mode not in ('legacy','transform','observe'):raise ValueError('Select a supported harness')
                path=Path(workspace).resolve()/'.github/hooks/ai-receipt.json'
                old=path.read_bytes() if path.exists() else None
                backup=None
                if old is not None:
                    if not yes('Back up and replace the existing AI Receipt hook (other hook files untouched)?'):continue
                    backup=path.with_name(path.name+'.backup-'+str(time.time_ns()));path.rename(backup)
                try:result=install(workspace,mode=='legacy',mode=='transform',explicit_mode=True)
                except Exception:
                    if backup and not path.exists():backup.rename(path)
                    raise
                cfg['portable_settings'].append({'path':str(result),'backup':str(backup) if backup else None,'hash':hashlib.sha256(result.read_bytes()).hexdigest()});save(cfg)
        if key=='gemini':
            print('Gemini CLI telemetry adapter uses native trace operation names. Protobuf parsing requires opentelemetry-proto.')
            try:import opentelemetry.proto.collector.trace.v1.trace_service_pb2
            except ImportError:print('Install optional dependency using: '+sys.executable+' -m pip install "opentelemetry-proto>=1.30,<2". Protobuf traces are refused until available.')
            if yes('Back up and configure Gemini CLI local telemetry? Detailed traces are enabled locally and filtered before upload; log/metric streams are not collected'):
                r=configure_gemini(Path.home()/'.gemini/settings.json',base)
                if r:cfg['portable_settings'].append(r)
                save(cfg)
        if key in REVIEW_EVENTS:
            behavior = ('Copy only. The original prompt still runs.' if key == 'copilot'
                        else 'Accept a rewrite to request blocking and paste it manually.')
            if not yes('Enable user-wide prompt review for '+PLATFORMS[key][0]+'? '+behavior):
                continue
            r = configure_advice(review_path(key), key)
            if key == 'codex':
                print('Restart Codex CLI and review the hook with /hooks before trusting it.')
            if r:cfg['portable_settings'].append(r)
            cfg['portable_advice'].append(key);save(cfg)
    save(cfg)
    auto=sys.platform=='win32' and yes('Start the lightweight telemetry helper automatically at Windows sign-in?')
    start_helper(cfg,auto)
    print('Local setup finished. Fully close and reopen configured AI tools. Verify real activity in Receipts.')

def uninstall():
    cfg=load()
    if 'portable_active' not in cfg:raise ValueError('No portable setup')
    cfg['portable_active']=False;save(cfg)
    p=startup_path()
    if p:p.unlink(missing_ok=True)
    for rec in reversed(cfg.get('portable_settings',[])):
        if not restore(rec):print('Settings changed since setup; review backup manually:',rec['path'])
    try:request('/api/logout',{},cfg,timeout=10)
    except urllib.error.HTTPError as e:
        if e.code!=401:raise
    CONFIG.unlink(missing_ok=True);print('Disconnected. Local caches and backup files retained. Restart configured AI tools.')

def main():
    ap=argparse.ArgumentParser();ap.add_argument('action',nargs='?',default='connect',choices=['connect','check','disconnect','start']);ap.add_argument('--ticket',default=str(Path(__file__).parent.parent/'connection.json'));args=ap.parse_args()
    if args.action=='disconnect':return uninstall()
    if args.action=='check':
        cfg=load();me=request('/api/me',config=cfg);print('Authorised:',me.get('name'));base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
        try:
            with urllib.request.urlopen(base+'/health',timeout=2) as r:print('Local helper:',json.load(r).get('relay'))
        except Exception:print('Local helper not reachable; run Start-Helper.')
        print('Verify live receipts separately.');return
    if args.action=='start':return start_helper(load())
    if CONFIG.exists():
        old=load()
        if old.get('portable_active'):raise ValueError('Disconnect previous portable setup before reconnecting; avoids duplicate collection and unsafe account changes.')
        if old.get('relay_key'):raise ValueError('Disconnect the old VS Code extension connection first, then disable the extension.')
    p=Path(args.ticket);ticket=json.loads(p.read_text(encoding='utf-8'));rid,url,token=enrol(ticket)
    me=request('/api/me',config={'url':url,'token':token})
    if me.get('session_kind')!='device':raise ValueError('Device account required')
    # Install reviewed runtime into a stable per-user directory, not a temporary Downloads path.
    source=Path(__file__).parent.resolve()
    if source!=RUNTIME.resolve():shutil.copytree(source,RUNTIME,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    cfg={'url':url,'token':token,'user':me,'portable_active':True,'portable_settings':[]};save(cfg)
    p.unlink(missing_ok=True) # consumed ticket; the downloaded archive may still exist but cannot be reused
    # Run configuration from stable runtime so hook paths remain valid after deleting the extracted ZIP.
    if source!=RUNTIME.resolve():
        subprocess.run([sys.executable,str(RUNTIME/'portable_setup.py'),'_configure',rid],check=True)
    else:configure(cfg)

if __name__=='__main__':
    try:
        if len(sys.argv)==3 and sys.argv[1]=='_configure':
            configure(load())
            try:request('/api/connect/'+sys.argv[2]+'/configured',{},load(),timeout=8)
            except Exception:print('Device authorised; setup acknowledgement expired. Check actual receipts.')
        else:main()
    except (Exception,KeyboardInterrupt) as e:
        print('Setup stopped:',str(e) if isinstance(e,ValueError) else type(e).__name__,file=sys.stderr);sys.exit(1)

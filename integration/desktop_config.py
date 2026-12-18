"""Configuration transaction and helper lifecycle for the setup app."""
import hashlib,json,os,secrets,subprocess,sys,time,urllib.request,urllib.error
from pathlib import Path
from client import HOME,CONFIG,load,save,request
from portable_platforms import REVIEW_EVENTS,review_path,PLATFORMS,vscode_settings,configure_vscode,configure_gemini,configure_advice,restore,atomic
from install_hooks import install
from extension_bridge import reserve_port
from local_agents import discover,files
from runtime_command import command


def startup_path():
    return Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/Startup/AI-Receipt-Helper.cmd' if sys.platform=='win32' else None

def helper_health(cfg,timeout=0.7):
    if not cfg.get('relay_port') or not cfg.get('relay_key'):return False
    try:
        url=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}/health"
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=timeout) as r:
            return json.load(r).get('relay')=='ai-receipt'
    except Exception:return False

def start_helper(cfg, autostart):
    args = command('portable_worker.py')

    log_path = HOME / 'worker.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)

    if not helper_health(cfg):

        options = {}

        if sys.platform == 'win32':
            options['creationflags'] = (
                subprocess.CREATE_NO_WINDOW |
                subprocess.CREATE_NEW_PROCESS_GROUP
            )
        else:
            options['start_new_session'] = True

        with log_path.open('a', encoding='utf-8') as log:

            process = subprocess.Popen(
                args,
                cwd=str(Path(__file__).resolve().parent),
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                env=dict(
                    os.environ,
                    PYINSTALLER_RESET_ENVIRONMENT='1'
                ),
                **options
            )

        deadline = time.monotonic() + 30

        while time.monotonic() < deadline:

            if helper_health(cfg):
                break

            if process.poll() is not None:
                raise RuntimeError(
                    f'AI Receipt worker stopped. Check {log_path}'
                )

            time.sleep(0.25)

        else:
            raise RuntimeError(
                f'Telemetry relay unavailable. Check {log_path}'
            )

    p = startup_path()

    if p:
        if autostart:

            if any(c in ''.join(args) for c in '%!&|<>^\r\n'):
                raise ValueError('Unsupported startup path characters')

            startup_args = args.copy()

            atomic(
                p,
                (
                    '@echo off\r\n'
                    'start "" /min '
                    + subprocess.list2cmdline(startup_args)
                    + '\r\n'
                ).encode()
            )

        else:
            p.unlink(missing_ok=True)
            
def rollback(cfg):
    # Disable collection first; leave user edits alone rather than restoring over them.
    cfg['portable_active']=False;save(cfg)
    p=startup_path()
    if p:p.unlink(missing_ok=True)
    unresolved=[]
    for rec in reversed(cfg.get('portable_settings',[])):
        try:
            if not restore(rec):unresolved.append(rec)
        except OSError:unresolved.append(rec)
    cfg['portable_settings']=list(reversed(unresolved));cfg['portable_pending']=False
    cfg['portable_readers']=[];cfg['portable_advice']=[];cfg['relay_key']=None;cfg['relay_port']=None
    cfg['private_reuse_enabled']=False
    cfg['auto_share_answers']=cfg['cache_enabled']=cfg['auto_cache']=cfg['repo_index']=cfg['routing_consent']=cfg['compression_consent']=cfg['matching_consent']=cfg['cache_policy_v2']=False
    save(cfg)
    return unresolved


def configure(cfg,selection,workspace,mode,cache,repo,routing,advice,autostart,compression=False,matching=False,auto_share=False):
    selection=list(dict.fromkeys(selection))
    if not selection or any(s not in PLATFORMS for s in selection):raise ValueError('Select at least one supported AI application.')
    if cfg.get('portable_active') or cfg.get('portable_settings'):raise ValueError('Disconnect the previous setup before changing tools.')
    me=request('/api/me',config=cfg,timeout=8)
    if me.get('session_kind')!='device' or me.get('id')!=cfg['user']['id']:raise ValueError('Device authorisation no longer valid. Disconnect and sign in again.')
    root=Path(workspace).resolve() if workspace else None
    if root and not root.is_dir():raise ValueError('Choose an existing trusted workspace folder.')
    if mode not in ('legacy','transform','observe'):raise ValueError('Unsupported Copilot harness')
    if 'gemini' in selection:
        try:from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        except ImportError:raise ValueError('Gemini telemetry requires the bundled protobuf dependency. Use the built installer or install the developer dependency.')
    workspace_hooks = bool(root and "vscode" in selection)
    reviews = set(selection if advice is True else advice or []) & set(selection) & set(REVIEW_EVENTS)
    capture = bool(cache and (workspace_hooks or 'codex' in reviews))
    reuse = bool(cache and (workspace_hooks or reviews))
    cfg.update(
        portable_active=False, portable_pending=True, portable_readers=[], portable_advice=[],
        portable_since=time.time(), portable_settings=[], relay_port=reserve_port(),
        relay_key=secrets.token_urlsafe(32), cache_policy_v2=capture, cache_enabled=reuse,
        private_reuse_enabled=reuse, auto_cache=capture,
        repo_index=bool(repo and (workspace_hooks or reviews)), routing_consent=bool(routing),
        semantic=False, compression_consent=bool(compression), matching_consent=bool(matching),
        auto_share_answers=bool(auto_share and workspace_hooks and capture and matching), answer_policy_v3=True,
    )
    save(cfg)
    def record(rec):
        if rec:cfg['portable_settings'].append(rec);save(cfg)
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    try:
        for key in selection:
            if key in ('copilot','claude','codex','cursor'):
                cfg['portable_readers'].append(key)
                if key=='cursor':
                    roots,pattern,_=discover()['cursor'];cfg['cursor_baseline']=[hashlib.sha256(str(p.resolve()).encode()).hexdigest() for p in files(roots,pattern)]
            if key=='vscode':
                record(configure_vscode(vscode_settings(),base))
                if root:
                    path=root/'.github/hooks/ai-receipt.json';backup=None
                    if path.exists():
                        backup=path.with_name(path.name+'.backup-'+str(time.time_ns()));path.rename(backup)
                    try:result=install(root,mode=='legacy',mode=='transform',explicit_mode=True)
                    except Exception:
                        if backup and not path.exists():backup.rename(path)
                        raise
                    record({'path':str(result),'backup':str(backup) if backup else None,'hash':hashlib.sha256(result.read_bytes()).hexdigest()})
            if key=='gemini':record(configure_gemini(Path.home()/'.gemini/settings.json',base))
            if key in REVIEW_EVENTS and (advice is True or (advice and key in advice)):
                record(configure_advice(review_path(key), key))
                cfg['portable_advice'].append(key)
        if compression and 'codex' in reviews:
            from codex_transport_setup import install as install_codex_transport
            record(install_codex_transport())
        cfg['portable_active']=True;cfg['portable_pending']=False;cfg['portable_selected']=selection;cfg['portable_autostart']=autostart;save(cfg)
        start_helper(cfg,autostart)
    except Exception:
        unresolved=rollback(cfg)
        if unresolved:raise ValueError('Configuration failed and some settings changed during setup. Review the backups before retrying.')
        raise
    return cfg


def disconnect(cfg):
    # A window opened by account A must never remove account B's configuration.
    if not CONFIG.exists() or load().get("token") != cfg.get("token"):
        return [],False
    cfg=load()
    unresolved=rollback(cfg)
    try:request('/api/logout',{},cfg,timeout=8);revoked=True
    except urllib.error.HTTPError as e:revoked=e.code==401
    except Exception:revoked=False
    if unresolved:
        save({"portable_settings":cfg["portable_settings"], "portable_active":False})
    else:CONFIG.unlink(missing_ok=True)
    return unresolved,revoked

def revoked(cfg):
    try:
        request("/api/me",config=cfg,timeout=5)
    except urllib.error.HTTPError as exc:
        return exc.code==401
    except (OSError,ValueError):
        pass
    return False

"""One-time browser pairing and integration configuration; no resident GUI."""
import argparse, getpass, os, socket, subprocess, sys, urllib.parse, json
from client import load, save, request, validate_url, CONFIG
from install_hooks import install

def main():
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='action',required=True)
    pair=sub.add_parser('pair');pair.add_argument('--server',required=True);pair.add_argument('--label',default=socket.gethostname());pair.add_argument('--allow-routing-text',action='store_true',help='Opt in to transient cloud classification of non-sensitive standalone prompt text')
    pair.add_argument(
    '--allow-local-cache',
    action=argparse.BooleanOptionalAction,
    default=True,
    help='Automatically cache eligible answers privately'
);pair.add_argument('--allow-team-answer-sharing',action='store_true',help='Authorise eligible standalone answers to be shared automatically with your authorised team for seven days');pair.add_argument(
            '--allow-repo-index',
            action=argparse.BooleanOptionalAction,
            default=True,
            help='Enable local repository indexing'
        )
    hook=sub.add_parser('install-copilot');hook.add_argument('workspace');hook.add_argument('--legacy',action='store_true');hook.add_argument('--transform',action='store_true')
    launch=sub.add_parser('launch');launch.add_argument('command',nargs=argparse.REMAINDER)
    pref=sub.add_parser('preferences');pref.add_argument('--allow-routing-text',choices=['yes','no']);pref.add_argument('--model');pref.add_argument('--available-model',action='append')
    pref.add_argument('--repo-index',choices=['yes','no']);pref.add_argument('--auto-cache',choices=['yes','no'],help='Opt in to local automatic caching of eligible standalone Copilot answers');pref.add_argument('--cache',choices=['yes','no']);pref.add_argument('--team-answer-sharing',choices=['yes','no'],help='Account-level approval of automatic team answer publication');pref.add_argument('--semantic',choices=['yes','no'])
    sub.add_parser('cache-answer');sub.add_parser('revoke')
    a=p.parse_args()
    if a.action=='pair':
        url=validate_url(a.server);code=getpass.getpass('Paste one-time code from dashboard Devices: ')
        data=request('/api/devices/pair',{'code':code,'label':a.label}, {'url':url},timeout=15)
        save({'url':url,'token':data['token'],'user':data['user'],'routing_consent':a.allow_routing_text,'cache_policy_v2':a.allow_local_cache or a.allow_team_answer_sharing,'cache_enabled':a.allow_local_cache or a.allow_team_answer_sharing,'auto_cache':a.allow_local_cache or a.allow_team_answer_sharing,'matching_consent':a.allow_team_answer_sharing,'auto_share_answers':a.allow_team_answer_sharing,'answer_policy_v3': True,'repo_index': a.allow_repo_index,'semantic': True});print('Paired as',data['user']['email'])
    elif a.action == 'install-copilot':
        from pathlib import Path

        cfg = load()
        workspace = Path(a.workspace).resolve()

        path = install(
            workspace,
            legacy=a.legacy,
            transform=a.transform,
            explicit_mode=True,
            replace=True
        )

        cfg.update(
            legacy=a.legacy,
            transform=a.transform
        )

        save(cfg)

        print('Hooks installed successfully')
        print('Workspace:', workspace)
        print('Configuration:', path)
    elif a.action=='launch':
        cfg=load();cmd=a.command
        if cmd and cmd[0]=='--':cmd=cmd[1:]
        if not cmd:p.error('Specify a command')
        env = os.environ.copy()

        headers = "Authorization=Bearer " + cfg["token"]

        env.update(
            COPILOT_OTEL_ENABLED="true",
            COPILOT_OTEL_ENDPOINT=cfg["url"],
            COPILOT_OTEL_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_ENDPOINT=cfg["url"],
            OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=cfg["url"] + "/v1/traces",
            OTEL_EXPORTER_OTLP_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_TRACES_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_HEADERS=headers,
            OTEL_EXPORTER_OTLP_TRACES_HEADERS=headers,
            OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT="false",
            COPILOT_OTEL_CAPTURE_CONTENT="false"
        )
        if sys.platform=='win32' and cmd[0]=='code':
            # code.cmd is a trusted installed launcher; use Code.exe if cmd is unavailable.
            import shutil
            path=shutil.which('code')
            if not path:p.error('VS Code launcher not on PATH; specify Code.exe')
            # Avoid shell interpretation of arguments supplied by the caller.
            if path.lower().endswith('.cmd'):
                from pathlib import Path
                exe=Path(path).resolve().parent.parent/'Code.exe'
                if exe.exists():cmd[0]=str(exe)
        raise SystemExit(subprocess.call(cmd,env=env))
    elif a.action=='preferences':
        cfg=load()
        if a.allow_routing_text is not None:cfg['routing_consent']=a.allow_routing_text=='yes'
        if a.model is not None:cfg['selected_model']=a.model
        if a.available_model is not None:cfg['available_model_ids']=a.available_model
        if a.cache is not None:cfg['cache_policy_v2']=cfg['cache_enabled']=a.cache=='yes'
        if a.auto_cache is not None:cfg['auto_cache']=a.auto_cache=='yes'
        if a.team_answer_sharing is not None:
            cfg['auto_share_answers']=a.team_answer_sharing=='yes'
            if cfg['auto_share_answers']:cfg['cache_policy_v2']=cfg['cache_enabled']=cfg['auto_cache']=cfg['matching_consent']=True
        if a.repo_index is not None:cfg['repo_index']=a.repo_index=='yes'
        if a.semantic is not None:cfg['semantic']=a.semantic=='yes'
        # User preference is not proof of actual model or full context; native hooks remain conservative.
        save(cfg);print('Preferences saved')
    elif a.action=='cache-answer':
        from local_cache import remember
        cfg=load()
        if not cfg.get('cache_enabled'):p.error('Enable explicit approved local cache first')
        prompt=getpass.getpass('Stable standalone prompt: ');model=input('Actual model ID: ');answer=getpass.getpass('Approved answer: ')
        if not remember(prompt,model,answer,cfg['user']['id'],cfg.get('semantic',False)):p.error('Secure local cache is unavailable')
        print('Stored encrypted locally with expiry')
    elif a.action=='revoke':
        request('/api/logout',{},load());CONFIG.unlink(missing_ok=True);print('Device revoked')
if __name__=='__main__':main()

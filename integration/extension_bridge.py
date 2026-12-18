"""Local Windows extension bridge. Credentials travel over stdin and DPAPI, not CLI args."""
import json, sys, secrets, socket, urllib.error, os
from pathlib import Path
from client import load, save, request, validate_url, CONFIG
from install_hooks import install


def info(cfg):
    return {'url':cfg['url'],'user':cfg['user'],'relay_port':cfg.get('relay_port'),
            'relay_key':cfg.get('relay_key'),'cache':bool(cfg.get('private_reuse_enabled',True)),
            'repo':bool(cfg.get('repo_index')),'routing':bool(cfg.get('routing_consent')), 'matching':bool(cfg.get('matching_consent')), 'compression':bool(cfg.get('compression_consent')), 'autoShare':bool(cfg.get('auto_share_answers')), 'answerPolicyReviewed':bool(cfg.get('answer_policy_v3'))}


def reserve_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));return s.getsockname()[1]


def main(action,data):
    if action=='status':
        if not CONFIG.exists(): return None
        current=load()
        if current.get("desktop_authorized") or current.get("portable_settings"):
            return {"managedBySetup": True, "active": bool(current.get("portable_active"))}
        return info(current)
    if action=='save':
        url=validate_url(data['url']); token=data['token']
        me=request('/api/me',config={'url':url,'token':token},timeout=10)
        if me.get('session_kind')!='device':raise ValueError('Device authorisation required')
        old=load() if CONFIG.exists() else {}
        if old.get("desktop_authorized") or old.get("portable_settings"):
            raise ValueError("Disconnect through AI Receipt Setup first")
        if old.get("token") and old["token"]!=token:
            try: request("/api/logout",{},old,timeout=8)
            except urllib.error.HTTPError as exc:
                if exc.code!=401:raise
        cfg={'url':url,'token':token,'user':me,'relay_port':reserve_port(),'relay_key':secrets.token_urlsafe(32),
             'private_reuse_enabled':True,'cache_enabled':False,'auto_cache':False,'repo_index':False,'routing_consent':False,'semantic':False,'cache_policy_v2':False,'matching_consent':False,'compression_consent':False,'auto_share_answers':False,'answer_policy_v3':False}
        # Keep previously approved preferences only if same account and origin.
        if old.get('url')==url and old.get('user',{}).get('id')==me['id']:
            for key in ('cache_enabled','auto_cache','repo_index','routing_consent','semantic','cache_policy_v2','matching_consent','compression_consent','auto_share_answers','answer_policy_v3'):
                cfg[key]=bool(old.get(key))
            cfg['private_reuse_enabled']=bool(old.get('private_reuse_enabled',True))
        save(cfg);return info(cfg)
    cfg=load()
    if cfg.get("desktop_authorized") or cfg.get("portable_settings"):
        raise ValueError("This device is managed by AI Receipt Setup")
    if action=="forget_revoked":
        if cfg.get("relay_key")!=data.get("key"):return False
        try:request("/api/me",config=cfg,timeout=8)
        except urllib.error.HTTPError as exc:
            if exc.code==401 and load().get("token")==cfg.get("token"):
                CONFIG.unlink(missing_ok=True)
                return True
            raise
        return False
    if action=='check':
        request('/api/me',config=cfg,timeout=8);return info(cfg)
    if action=='configured':
        request('/api/connect/'+data['id']+'/configured',{},cfg,timeout=8);return {'ok':True}
    if action=='preferences':
        if data.get('expected_relay_key') != cfg.get('relay_key'):
            raise ValueError('Account changed while preferences were open')
        request('/api/me',config=cfg,timeout=8)
        if data.get('cancelled') is True:
            cfg['answer_policy_v3']=True
            if load().get('token') != cfg.get('token'):raise ValueError('Account changed while preferences were open')
            save(cfg);return info(cfg)
        for key,source in [('cache_enabled','cache'),('auto_cache','cache'),('repo_index','repo'),('routing_consent','routing'),('cache_policy_v2','cache'),('matching_consent','matching'),('compression_consent','compression'),('auto_share_answers','autoShare')]:
            if source in data:cfg[key]=data[source] is True
        if 'cache' in data: cfg['private_reuse_enabled']=data['cache'] is True
        cfg['auto_share_answers']=bool(cfg.get('auto_share_answers') and cfg.get('cache_enabled') and cfg.get('matching_consent'))
        cfg['answer_policy_v3']=True
        if load().get('token') != cfg.get('token'):raise ValueError('Account changed while preferences were open')
        save(cfg);return info(cfg)
    if action=='install':
        mode=data['mode'];root=Path(data['workspace']).resolve()
        if mode not in ('legacy','transform','observe'):raise ValueError('Choose a supported harness')
        path=root/'.github'/'hooks'/'ai-receipt.json'
        if path.exists() and data.get('replace') is True:
            # The user explicitly approved backing up and replacing this one file.
            backup=path.with_name('ai-receipt.json.backup-'+secrets.token_hex(6))
            path.rename(backup)
            try: result=install(root,mode=='legacy',mode=='transform',explicit_mode=True)
            except Exception:
                if not path.exists():backup.rename(path)
                raise
            return {'path':str(result),'backup':str(backup)}
        return {'path':str(install(root,mode=='legacy',mode=='transform',explicit_mode=True))}
    if action=='disconnect':
        try: request('/api/logout',{},cfg,timeout=10)
        except urllib.error.HTTPError as e:
            if e.code!=401:raise
        CONFIG.unlink(missing_ok=True);return {'ok':True}
    raise ValueError('Unknown action')

if __name__=='__main__':
    try:
        print(json.dumps({'result':main(sys.argv[1],json.load(sys.stdin))}))
    except urllib.error.HTTPError as e:
        print(json.dumps({'error':f'Server returned HTTP {e.code}','status':e.code}));sys.exit(1)
    except Exception as e:
        # Avoid printing secrets or raw payloads in errors.
        print(json.dumps({'error':str(e) if isinstance(e,ValueError) else type(e).__name__}));sys.exit(1)

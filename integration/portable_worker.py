"""Opt-in per-user background helper; no model request proxy or graphical companion."""
import sys,time,threading,hashlib
from client import load,request
from local_agents import discover,files,parse,attr
from telemetry_relay import Server

def eligible_rows(agent,rows,cutoff):
    return [s for s in rows if int(s['startTimeUnixNano'])>=int(cutoff*1e9)]

def collect(cfg,state):
    registry=discover()
    for agent in cfg.get('portable_readers',[]):
        if agent not in ('copilot','claude','codex','cursor'):continue
        roots,pattern,_=registry[agent]
        for path in files(roots,pattern):
            try:
                if agent=='cursor' and hashlib.sha256(str(path.resolve()).encode()).hexdigest() in cfg.get('cursor_baseline',[]):continue
                st=path.stat();sig=(st.st_size,st.st_mtime_ns)
                if state.get(path)==sig or st.st_mtime<cfg['portable_since']:continue
                rows=eligible_rows(agent,parse(agent,path),cfg['portable_since'])
                # Stable span IDs allow retries; don't combine native and log readers for same surface.
                for i in range(0,len(rows),200):
                    body={'resourceSpans':[{'resource':{'attributes':[attr('service.name',agent+'-local-log')]},'scopeSpans':[{'spans':rows[i:i+200]}]}]}
                    request('/v1/traces',body,cfg,timeout=12)
                state[path]=sig
            except Exception:
                # Files may be incomplete or server unavailable; retry next scan without logging content.
                continue

def run():
    cfg=load()
    if not cfg.get('portable_active'):return
    from desktop_service import ensure_local
    ensure_local(cfg["url"])
    key=cfg['relay_key']; server=Server(cfg['relay_port'],key,sanitize=True)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();state={}
    try:
        while True:
            now=load()
            if not now.get('portable_active') or now.get('relay_key')!=key or now.get('token')!=cfg['token']:break
            from desktop_config import revoked,disconnect
            if revoked(now):
                # A running setup window holds this lock and handles its own cleanup.
                from desktop_setup import setup_lock
                try:
                    with setup_lock():disconnect(now)
                except ValueError:pass
                break
            collect(now,state)
            for _ in range(10):
                time.sleep(1)
                current = load()
                if not current.get('portable_active') or current.get('relay_key') != key:
                    return
    finally:server.shutdown();server.server_close()
if __name__=='__main__':
    try:run()
    except Exception as e:print('AI Receipt helper stopped: '+type(e).__name__,file=sys.stderr);sys.exit(1)

"""Host-side, opt-in metadata reader. No prompt, response, path or tool arguments sent."""
import argparse, hashlib, json, os, shutil, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def discover(home=None):
    h = Path(home or Path.home()); app = Path(os.getenv('APPDATA', str(h / '.config'))); local = Path(os.getenv('LOCALAPPDATA', str(h / '.local/share')))
    claude = Path(os.getenv('CLAUDE_CONFIG_DIR', str(h / '.claude')))
    codex = Path(os.getenv('CODEX_HOME', str(h / '.codex')))
    return {
        'claude': ([claude/'projects', app/'Claude/projects'], '**/*.jsonl', 'claude'),
        'codex': ([codex/'sessions', codex/'archived_sessions', local/'Codex/sessions'], '**/rollout-*.jsonl', 'codex'),
        'copilot': ([h/'.copilot/session-state', app/'copilot/session-state'], '**/events.jsonl', 'copilot'),
        'cursor': ([h/'.cursor/projects', app/'Cursor/projects'], '**/agent-transcripts/**/*.jsonl', 'cursor-agent'),
        'gemini': ([h/'.gemini/tmp'], '**/chats/session-*.json', 'gemini'),
        'opencode': ([Path(os.getenv('XDG_DATA_HOME', str(h/'.local/share')))/'opencode', app/'opencode'], 'opencode.db', 'opencode'),
    }


def files(roots, pattern):
    seen=set()
    for root in roots:
        if not root.is_dir(): continue
        for p in root.glob(pattern):
            try:
                resolved=p.resolve()
                if p.is_symlink() or not resolved.is_relative_to(root.resolve()) or resolved in seen or not p.is_file(): continue
                seen.add(resolved); yield p
            except OSError: continue


def n(obj, key):
    v=obj.get(key)
    return v if type(v) is int and 0 <= v < 2**63 else None


def timestamp(value):
    try:
        if not isinstance(value,str): return None
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        if d.tzinfo is None: return None
        return str(int(d.timestamp()*1e9))
    except (ValueError, OverflowError, OSError): return None


def safe_label(v):
    # Only short identifiers, not free text, paths, commands or arguments.
    import re
    return v if isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_.:@-]{1,120}',v) else 'Unknown'


def parse(agent, path):
    if path.stat().st_size > 64*1024*1024: return []
    records={}; session=path.stem if agent!='copilot' else path.parent.name
    trace=digest(agent,session)[:32]; model='Unknown'; previous=None
    def add(key, ts, op, model=None, counts=None, tool=None):
        if ts is None: return
        attrs={'gen_ai.operation.name':op,'gen_ai.conversation.id':trace}
        if model is not None: attrs['gen_ai.response.model']=safe_label(model)
        if tool is not None: attrs['gen_ai.tool.name']=safe_label(tool)
        if counts:
            for k,v in zip(('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens'),counts):
                if v is not None: attrs[k]=v
        sid=digest(agent,session,key)[:16]
        if sid in records and counts and op=='chat':
            old=next((a['value'].get('intValue') for a in records[sid]['attributes'] if a['key']=='output_tokens'),None)
            if old is not None and (counts[1] is None or counts[1]<old): return
        records[sid]={'name':op,'traceId':trace,'spanId':sid,'startTimeUnixNano':ts,'attributes':[attr(k,v) for k,v in attrs.items()]}
    with path.open(encoding='utf-8',errors='replace') as f:
        for idx,line in enumerate(f):
            if not line.endswith('\n'): continue # retry partially written records
            try: e=json.loads(line)
            except ValueError: continue
            if not isinstance(e,dict): continue
            ts=timestamp(e.get('timestamp')); kind=e.get('type'); m=e.get('message') or {}; p=e.get('payload') or {}; d=e.get('data') or {}
            if not all(isinstance(x,dict) for x in (m,p,d)): continue
            if agent=='claude' and kind=='assistant':
                u=m.get('usage') or {}; key=m.get('id') or e.get('uuid') or idx
                if isinstance(u,dict) and u:
                    i,o,r,w=[n(u,k) for k in ('input_tokens','output_tokens','cache_read_input_tokens','cache_creation_input_tokens')]
                    total=i+(r or 0)+(w or 0) if i is not None else None
                    add(['usage',key],ts,'chat',m.get('model','Unknown'),(total,o,r,w))
            if agent=='claude' and kind=='assistant' or agent=='cursor' and e.get('role')=='assistant':
                for j,b in enumerate(m.get('content') or []):
                    if isinstance(b,dict) and b.get('type')=='tool_use':
                        # Cursor logs often lack timestamps: file mtime is explicitly approximate.
                        t=ts or (str(path.stat().st_mtime_ns) if agent=='cursor' else None)
                        add(['tool',b.get('id') or [idx,j]],t,'execute_tool',tool=b.get('name'))
            if agent=='codex':
                if kind=='turn_context': model=p.get('model',model)
                if kind=='event_msg' and p.get('type')=='token_count':
                    info=p.get('info') or {}; total=info.get('total_token_usage') or {}; last=info.get('last_token_usage') or {}
                    if not isinstance(total,dict) or not total: continue
                    now=tuple(n(total,k) for k in ('input_tokens','output_tokens','cached_input_tokens'))
                    if now==previous: continue
                    counts=tuple(v-(old or 0) if v is not None and (old is None or v>=old) else None for v,old in zip(now,previous or (None,)*3))
                    previous=now
                    if any(v is not None and v>0 for v in counts): add(['usage',idx],ts,'chat',info.get('model',model),(*counts,0))
                if kind=='response_item' and p.get('type') in ('function_call','custom_tool_call','local_shell_call'):
                    add(['tool',p.get('call_id') or idx],ts,'execute_tool',tool=p.get('name') or p.get('type'))
            if agent=='copilot':
                if kind=='session.start': model=d.get('selectedModel',model)
                if kind=='session.model_change': model=d.get('newModel',model)
                if kind=='session.auto_mode_resolved': model=d.get('chosenModel',model)
                if kind=='session.usage_record':
                    u=d.get('usage') or d
                    add(['usage',e.get('id') or idx],ts,'chat',u.get('model',model),tuple(n(u,k) for k in ('inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens')))
                if kind=='assistant.message':
                    for j,b in enumerate(d.get('toolRequests') or []):
                        if isinstance(b,dict): add(['tool',b.get('toolCallId') or b.get('id') or [idx,j]],ts,'execute_tool',tool=b.get('name'))
    return list(records.values())


def attr(k,v): return {'key':k,'value':{'intValue' if type(v) is int else 'stringValue':v}}


def send(agent, spans, endpoint, profile):
    from client import load,request
    cfg=load()
    attrs={'service.name':agent+'-local-log'}
    for i in range(0,len(spans),200):
        body={'resourceSpans':[{'resource':{'attributes':[attr(k,v) for k,v in attrs.items()]},'scopeSpans':[{'spans':spans[i:i+200]}]}]}
        request('/otel/v1/traces',body,cfg,timeout=15)


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--discover',action='store_true'); ap.add_argument('--agents',nargs='+',choices=['claude','codex','copilot','cursor']); ap.add_argument('--watch',action='store_true'); ap.add_argument('--endpoint',default='http://127.0.0.1:8000/otel/v1/traces')
    for k in ('org','dept','team','member','project'): ap.add_argument('--'+k,default='Unassigned')
    args=ap.parse_args(); registry=discover(); state={}
    if args.discover or not args.agents:
        for agent,(roots,pattern,exe) in registry.items():
            found=any(r.is_dir() for r in roots); cli=bool(shutil.which(exe)); print(f'{agent}: log directory={found}, CLI on PATH={cli}, reader={agent in ("claude","codex","copilot","cursor")}')
        if not args.agents: return
    while True:
        for agent in args.agents:
            roots,pattern,_=registry[agent]; sent=0
            for p in files(roots,pattern):
                try:
                    st=p.stat(); signature=(st.st_size,st.st_mtime_ns)
                    if state.get(p)==signature: continue
                    rows=parse(agent,p); send(agent,rows,args.endpoint,{k:getattr(args,k) for k in ('org','dept','team','member','project')}); state[p]=signature; sent+=len(rows)
                except (OSError,ValueError,TypeError,AttributeError) as exc: print(f'{agent}: skipped/retry ({type(exc).__name__})')
            print(f'{agent}: {sent} metadata records submitted',flush=True)
        if not args.watch: break
        time.sleep(10)

if __name__=='__main__': main()

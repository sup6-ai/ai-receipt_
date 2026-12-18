"""Observe applied Copilot prompt compression without collecting prompt content.

The runtime persists its model-facing rewrite in a user.message transcript
entry. An approval alone is not evidence; compare the exact local digest with
a fresh completed turn. Unknown transcript formats fail closed for accounting.
"""
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from uuid import UUID
from client import HOME, load
from analysis_rules import fingerprint
import auto_cache


def debug(reason):
    # Fixed reason strings only: never log prompt content, credentials or paths.
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        with (HOME / 'cache_debug.log').open('a', encoding='utf-8') as log:
            log.write(f'{datetime.now()} | EXECUTION | {reason}\n')
    except OSError:
        pass


def identity(cfg, payload):
    sid = payload.get('sessionId') or payload.get('session_id')
    cwd = payload.get('cwd')
    user = cfg.get('user') or {}
    if not (isinstance(sid, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,160}', sid)
            and isinstance(cwd, str) and Path(cwd).is_absolute()
            and cfg.get('token') and user.get('id') and user.get('org_id')):
        return None
    binding = fingerprint([cfg.get('url'), cfg['token'], user['org_id'], user['id'], os.path.normcase(str(Path(cwd).resolve()))])
    return sid, binding


def path_for(cfg, payload):
    ident = identity(cfg, payload)
    if ident:
        return HOME / 'pending_execution' / (fingerprint(list(ident)) + '.json')


def content_digest(cfg, text):
    return hmac.new(cfg['token'].encode(), text.encode('utf-8'), hashlib.sha256).hexdigest()


def write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Bound abandoned turn markers to the existing one-day capture horizon.
    for old in path.parent.glob('*.json'):
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink(missing_ok=True)
        except OSError:
            pass
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='execution-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def clear(cfg, payload):
    try:
        path = path_for(cfg, payload)
        if path and path.exists():
            path.unlink(missing_ok=True)
            debug("Previous pending marker cleared at next submission")
    except Exception as exc:
        debug("Clear failed: " + type(exc).__name__)


def arm(cfg, payload, finding_id, text, pending=False):
    try:
        path = path_for(cfg, payload)
        if not path:
            debug('Arm skipped: missing session, workspace or account binding'); return
        if not cfg.get('compression_consent') or not text:
            debug('Arm skipped: no compression consent or rewrite'); return
        UUID(finding_id)
        write(path, dict(finding_id=finding_id, digest=content_digest(cfg, text),
                         created=time.time(), pending=bool(pending)))
        debug('Approval marker saved; awaiting rewrite' if pending else 'Rewrite marker saved')
    except Exception as exc:
        debug('Arm failed: ' + type(exc).__name__)  # fail open for optimisation


def bind_rewrite(cfg, payload, candidate, rewrite):
    try:
        path = path_for(cfg, payload)
        if not path or not path.exists():
            debug('Bind skipped: no pending marker'); return
        data = json.loads(path.read_text(encoding='utf-8'))
        if data['pending'] and 0 <= time.time() - data['created'] <= 86400 and hmac.compare_digest(data['digest'], content_digest(cfg, candidate)):
            arm(cfg, payload, data['finding_id'], rewrite)
        else:
            debug('Bind skipped: pending candidate no longer matches')
    except Exception as exc:
        debug('Bind failed: ' + type(exc).__name__)


def event_time(value):
    if isinstance(value, str):
        try:
            t = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return t.timestamp() if t.tzinfo else None
        except (ValueError, OverflowError, OSError):
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 1e12 <= value < 1e14:
        return value / 1000
    return None


def completed_message(cfg, payload, marker):
    """Return an event identifier, not transcript content. Never infer from token totals."""
    if payload.get('stopReason', payload.get('stop_reason')) != 'end_turn' or any(payload.get(k) for k in ('agentId','agent_id','parentAgentId','parent_agent_id')):
        debug('Completion skipped: stop is not a successful root turn'); return None
    path = auto_cache.path_for(payload)
    if not path:
        debug('Completion skipped: unsupported transcript path'); return None
    sid = identity(cfg, payload)[0]
    limit = int(os.getenv('AI_RECEIPT_TRANSCRIPT_TURN_BYTES', '4000000'))
    if limit <= 0:
        debug("Completion skipped: transcript limit disabled"); return None
    latest = None
    seen_reply = failed = False
    first = True
    with path.open('rb') as stream:
        while True:
            line = stream.readline(limit+1)
            if not line: break
            if len(line) > limit:
                debug("Completion skipped: transcript event exceeds limit"); return None
            if not line.strip(): continue
            row = json.loads(line.decode('utf-8-sig'))
            if not isinstance(row, dict) or not isinstance(row.get('data'), dict):
                debug('Completion skipped: unsupported event structure'); return None
            data = row['data']; kind = row.get('type')
            if first:
                first = False
                if kind != 'session.start' or data.get('version') != 1 or data.get('sessionId') != sid:
                    debug('Completion skipped: unsupported session header'); return None
            if kind == 'user.message':
                latest = None
                seen_reply = failed = False
                message_id = row.get('id')
                timestamp = event_time(row.get('timestamp'))
                content = data.get('content')
                if (isinstance(message_id, str) and 0 < len(message_id) <= 180 and timestamp is not None
                        and marker['created'] <= timestamp <= time.time()+5
                        and isinstance(content, str) and not row.get('agentId')
                        and hmac.compare_digest(marker['digest'], content_digest(cfg, content))):
                    latest = message_id
            elif latest:
                # A single user submission may involve many assistant turns and tools.
                # A new root assistant turn is not a failure; the final root reply
                # still has to be observed before the successful agentStop.
                root = not any(row.get(k) or data.get(k) for k in
                               ('agentId', 'agent_id', 'parentAgentId', 'parent_agent_id', 'parentToolCallId'))
                if kind == 'assistant.turn_start' and root:
                    seen_reply = False
                if kind in ('abort','session.error') or data.get('aborted'):
                    failed = True
                if kind == 'assistant.message' and isinstance(data.get('content'),str) and data['content'].strip() and root and not data.get('toolRequests') and data.get('phase') in (None,'response','final_answer'):
                    seen_reply = True
    # Stop itself confirms end_turn even if the terminal transcript event has
    # not yet been flushed; a fresh model-facing entry and root reply are required.
    if not latest:
        debug('Completion skipped: no fresh matching rewritten user message'); return None
    if failed:
        debug('Completion skipped: transcript indicates failure'); return None
    if not seen_reply:
        debug('Completion skipped: no final root assistant reply'); return None
    debug('Completed rewritten turn verified')
    return latest


def account_binding(cfg):
    user = cfg.get('user') or {}
    if not cfg.get('token') or not user.get('id') or not user.get('org_id'):
        return None
    return fingerprint([cfg.get('url'), cfg['token'], user['org_id'], user['id']])


def flush(cfg, request, limit=2):
    """Retry already-observed evidence after temporary network/server failure."""
    try:
        binding = account_binding(cfg)
        directory = HOME / 'pending_execution' / 'ready'
        if not binding or not directory.is_dir() or account_binding(load()) != binding:
            return 0
        delivered = 0
        for path in sorted(directory.glob('*.json'), key=lambda p: p.stat().st_mtime):
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                if not 0 <= time.time()-float(data['created']) <= 86400:
                    path.unlink(missing_ok=True); continue
                if data['binding'] != binding:
                    continue
                if delivered >= limit: break
                request('/api/hooks/execution',data['body'],cfg,timeout=2)
                debug('Execution report delivered')
                path.unlink(missing_ok=True)
                delivered += 1
            except Exception as exc:
                code = getattr(exc, 'code', None)
                debug('Execution delivery failed: ' + (str(code) if isinstance(code, int) else type(exc).__name__))
                # Keep this evidence for the next hook. Don't delay the prompt
                # by repeatedly trying an unreachable server.
                break
        return delivered
    except Exception:
        return 0


def confirm(cfg, payload, request):
    try:
        path = path_for(cfg, payload)
        if not path or not cfg.get('compression_consent'):
            debug('Confirm skipped: missing binding or compression consent'); return False
        if not path.exists():
            debug('Confirm skipped: no rewrite marker for this session'); return False
        marker = json.loads(path.read_text(encoding='utf-8'))
        if marker['pending'] or not 0 <= time.time()-marker['created'] <= 86400:
            debug('Confirm skipped: rewrite not bound or marker expired'); return False
        current = load()
        if identity(current,payload) != identity(cfg,payload) or not current.get('compression_consent'):
            debug('Confirm skipped: account or consent changed'); return False
        message_id = completed_message(cfg, payload, marker)
        if not message_id: return False
        sid = identity(cfg, payload)[0]
        body = dict(finding_id=marker['finding_id'], evidence_id=fingerprint(['copilot-transformed-turn',sid,message_id]),
                    session=hashlib.sha256(sid.encode()).hexdigest(), basis='native_transformed_turn')
        binding = account_binding(current)
        queued = HOME / 'pending_execution' / 'ready' / (fingerprint([binding, body['evidence_id']])+'.json')
        write(queued, dict(binding=binding, created=time.time(), body=body))
        path.unlink(missing_ok=True)
        return bool(flush(current,request))
    except Exception as exc:
        debug('Confirm failed: ' + type(exc).__name__)
        return False

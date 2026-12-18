"""Temporary Copilot response-capture probe. Logs schema only, not content."""
import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from pathlib import Path

PROMPT = 'AI Receipt response capture test: define Python in one sentence.'
LOG = Path(__file__).resolve().with_name('capture-probe-result.jsonl')
MARK = Path(__file__).resolve().with_name('capture-probe-session.json')


def emit(data):
    with LOG.open('a', encoding='utf-8') as f:
        f.write(json.dumps(data, ensure_ascii=True) + '\n')


def keys(value):
    return sorted(k for k in value if isinstance(k, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,79}', k)) if isinstance(value, dict) else []


def allowed_path(value):
    if not isinstance(value, str):
        return None
    try:
        p = Path(value).resolve(strict=True)
        roots = [Path.home()/'.copilot'/'session-state']
        if os.environ.get('COPILOT_HOME'):
            roots.append(Path(os.environ['COPILOT_HOME'])/'session-state')
        if os.environ.get('APPDATA'):
            roots += [Path(os.environ['APPDATA'])/name/'User' for name in ('Code', 'Code - Insiders')]
        if not any(p.is_relative_to(root.resolve()) for root in roots):
            return None
        if p.suffix != '.jsonl' or not p.is_file() or p.stat().st_size > 4_000_000:
            return None
        return p
    except (OSError, ValueError):
        return None


def run(event, payload):
    sid = payload.get('sessionId') or payload.get('session_id')
    sid_hash = hashlib.sha256(sid.encode()).hexdigest() if isinstance(sid, str) and sid else None
    prompt = payload.get('prompt')
    matches = isinstance(prompt, str) and prompt.strip() == PROMPT
    # Log only schema and booleans, even when validation fails.
    emit({'event': event + '_invoked', 'payload_keys': keys(payload),
          'session_id_present': sid_hash is not None,
          'test_prompt_matches': matches if event == 'submit' else None,
          'transcript_path_present': bool(payload.get('transcriptPath') or payload.get('transcript_path'))})
    if event == 'submit':
        if not matches:
            emit({'event': 'submit', 'status': 'test_prompt_not_matched'})
            return
        MARK.write_text(json.dumps({'session_hash': sid_hash}), encoding='utf-8')
        emit({'event': 'submit', 'status': 'test_prompt_matched'})
        return
    if not MARK.exists():
        emit({'event': 'stop', 'status': 'no_test_submission_marker'})
        return
    previous = json.loads(MARK.read_text(encoding='utf-8')).get('session_hash')
    if sid_hash is None or previous != sid_hash:
        emit({'event': 'stop', 'status': 'session_correlation_unavailable'})
        return
    info = {'event': 'stop', 'payload_keys': keys(payload), 'transcript_available': False}
    path = allowed_path(payload.get('transcriptPath') or payload.get('transcript_path'))
    if path:
        info['transcript_available'] = True
        with path.open(encoding='utf-8') as f:
            raw = f.read(4_000_001)
        if len(raw) > 4_000_000:
            info['status'] = 'resource_limit'
        else:
            shapes = {}
            for line in raw.splitlines():
                if not line.strip():
                    continue
                try: row = json.loads(line)
                except ValueError: continue
                if not isinstance(row, dict): continue
                kind = row.get('type')
                if not isinstance(kind, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,79}', kind):
                    kind = 'unknown'
                shape = shapes.setdefault(kind, {'count': 0, 'top_keys': [], 'data_keys': [], 'content_type': []})
                shape['count'] += 1
                shape['top_keys'] = sorted(set(shape['top_keys'] + keys(row)))
                data = row.get('data')
                shape['data_keys'] = sorted(set(shape['data_keys'] + keys(data)))
                if isinstance(data, dict) and 'content' in data:
                    shape['content_type'] = sorted(set(shape['content_type'] + [type(data['content']).__name__]))
            info['event_shapes'] = shapes
    else:
        info['status'] = 'no_supported_transcript_path'
    emit(info)
    MARK.unlink(missing_ok=True)


def install(workspace):
    root = Path(workspace).resolve()
    hooks = root/'.github'/'hooks'
    hooks.mkdir(parents=True, exist_ok=True)
    target = hooks/'ai-receipt-capture-probe.json'
    def command(event):
        argv = [sys.executable, str(Path(__file__).resolve()), 'run', event]
        return {'type': 'command', 'powershell': '& ' + ' '.join("'" + x.replace("'", "''") + "'" for x in argv), 'bash': shlex.join(argv), 'timeoutSec': 30}
    cfg = {'version': 1, 'hooks': {'userPromptSubmitted': [command('submit')], 'agentStop': [command('stop')]}}
    if target.exists() and json.loads(target.read_text(encoding='utf-8')) != cfg:
        raise SystemExit('Existing capture probe config differs; remove it manually first.')
    target.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    LOG.unlink(missing_ok=True)
    MARK.unlink(missing_ok=True)
    emit({'event': 'installed', 'status': 'ready'})
    print('Installed:', target)
    print('Fresh Copilot chat; submit exactly:', PROMPT)
    print('Schema-only log:', LOG)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='action', required=True)
    a = sub.add_parser('install'); a.add_argument('workspace')
    a = sub.add_parser('run'); a.add_argument('event', choices=['submit', 'stop'])
    args = p.parse_args()
    if args.action == 'install':
        install(args.workspace)
    else:
        try:
            emit({'event': args.event + '_started'})
            payload = json.load(sys.stdin)
            if isinstance(payload, dict): run(args.event, payload)
            else: emit({'event': args.event, 'status': 'non_object_payload'})
        except Exception as exc:
            try: emit({'event': args.event, 'status': 'error', 'error_type': type(exc).__name__})
            except OSError: pass
            print('Capture probe:', type(exc).__name__, file=sys.stderr)
        print('{}')

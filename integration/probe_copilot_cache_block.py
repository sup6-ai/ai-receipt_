"""Disposable native Copilot hook capability test; no real prompt content is logged."""
import argparse
import datetime
import json
from pathlib import Path
import sys
import shlex


def run(mode):
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        print('{}'); return 0
    # This test is intentionally limited to the exact harmless test prompt.
    if payload.get('prompt') != 'AI Receipt cancellation capability test':
        print('{}'); return 0
    path = Path(__file__).resolve().with_name('probe-result.jsonl')
    with path.open('a', encoding='utf-8') as f:
        f.write(json.dumps({'mode': mode, 'time': datetime.datetime.now(datetime.timezone.utc).isoformat()})+'\n')
    reason = 'AI Receipt test: prompt cancellation requested before model execution.'
    if mode == 'decision':
        print(json.dumps({'decision': 'block', 'reason': reason}))
    elif mode == 'legacy':
        print(json.dumps({'continue': False, 'stopReason': reason}))
    else:
        print(reason, file=sys.stderr)
        return 2
    return 0


def install(workspace, mode):
    root = Path(workspace).resolve()
    root.mkdir(parents=True, exist_ok=True)
    hookdir = root / '.github' / 'hooks'
    hookdir.mkdir(parents=True, exist_ok=True)
    path = hookdir / 'ai-receipt-block-probe.json'
    script = Path(__file__).resolve()
    argv = [sys.executable, str(script), 'run', mode]
    def ps(s): return "'" + s.replace("'", "''") + "'"
    cfg = {'version': 1, 'hooks': {'userPromptSubmitted': [{'type': 'command', 'powershell': '& ' + ' '.join(map(ps,argv)), 'bash': shlex.join(argv), 'timeoutSec': 30}]}}
    if path.exists():
        existing = json.loads(path.read_text(encoding='utf-8'))
        if existing != cfg:
            raise SystemExit('Remove the previous probe configuration before changing mode: '+str(path))
    path.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    print('Installed test hook:', path)
    print('Open this disposable folder in VS Code, trust it, select Copilot (not Local), and submit exactly:')
    print('AI Receipt cancellation capability test')
    print('Hook execution marker:', script.with_name('probe-result.jsonl'))
    print('Remove the test hook after the experiment. A marker proves invocation only, not cancellation.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='action', required=True)
    p = sub.add_parser('install'); p.add_argument('workspace'); p.add_argument('--mode', choices=['decision','legacy','exit2'], default='decision')
    p = sub.add_parser('run'); p.add_argument('mode', choices=['decision','legacy','exit2'])
    a = parser.parse_args()
    if a.action == 'install': install(a.workspace, a.mode)
    else: sys.exit(run(a.mode))

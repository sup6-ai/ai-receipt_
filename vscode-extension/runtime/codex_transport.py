"""Apply reviewed Caveman text to VS Code's outgoing Codex stdio requests."""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from client import load
from compression_client import caveman_proposal
from analysis_rules import token_estimate
from hook import popup, report_local


def bundled_codex():
    extensions = (Path.home() / '.vscode/extensions').resolve()
    for directory in reversed(os.get_exec_path()):
        path = Path(directory) / 'codex.exe'
        if (path.resolve().is_relative_to(extensions) and path.is_file()
                and path.parent.parent.parent.name.startswith('openai.chatgpt-')):
            return path
    return max(extensions.glob('openai.chatgpt-*/bin/windows-x86_64/codex.exe'),
               key=lambda path: path.stat().st_mtime, default=None)


def rewrite(line):
    message = json.loads(line)
    if message.get('method') not in ('turn/start', 'turn/steer', 'thread/queue/add', 'thread/queue/update'):
        return line
    params = message.get('params', {})
    texts = [part for part in params.get('input', []) if part.get('type') == 'text']
    if len(texts) != 1:
        return line
    part = texts[0]
    prompt = part['text']
    cfg = load()
    if not cfg.get('portable_active') or 'codex' not in cfg.get('portable_advice', []):
        return line
    proposal, engines = caveman_proposal(prompt, cfg)
    if engines != ['caveman']:
        return line
    # Preserve inline references by relocating their exact UTF-8 byte spans.
    before, after = prompt.encode(), proposal.encode()
    offsets = []
    for element in part.get('text_elements', []):
        span = element['byteRange']
        start, end = span['start'], span['end']
        if not 0 <= start < end <= len(before):
            return line
        anchor = before[start:end]
        if before.count(anchor) != 1 or after.count(anchor) != 1:
            return line
        offsets.append((span, after.index(anchor), len(anchor)))
    comparison = {'before': {'input': token_estimate(prompt), 'model': params.get('model')},
                  'after': {'input': token_estimate(proposal)}}
    item = {'kind': 'prompt_compression', 'comparison': comparison,
            'reason': 'Caveman prepared this shorter prompt for your Codex conversation.'}
    choice = popup([item], prompt, proposal, transform=True)
    status = choice['status']
    report_local(cfg, {'prompt': prompt, 'session_id': params.get('threadId'), 'model': params.get('model')},
                 'codex', 'prompt_compression', status, proposal)
    if status != 'accepted_transform_requested':
        return line
    part['text'] = proposal
    for span, start, length in offsets:
        span.update(start=start, end=start + length)
    return json.dumps(message, separators=(',', ':')).encode() + b'\n'


def main(args):
    exe = bundled_codex()
    if not exe:
        sys.exit('AI Receipt could not locate the Codex VS Code executable.')
    if 'app-server' not in args or 'proxy' in args:
        return subprocess.call([exe, *args])
    env = dict(os.environ, AI_RECEIPT_CODEX_TRANSPORT='1')
    # Codex writes directly to the editor. Only editor-to-Codex messages pass
    # through Python, and they are never written to a file.
    child = subprocess.Popen([exe, *args], env=env, stdin=subprocess.PIPE)
    def forward():
        try:
            for line in sys.stdin.buffer:
                try:
                    line = rewrite(line)
                except Exception as error:
                    print('AI Receipt review unavailable: ' + type(error).__name__, file=sys.stderr)
                child.stdin.write(line)
                child.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        finally:
            child.stdin.close()
    threading.Thread(target=forward, daemon=True).start()
    return child.wait()

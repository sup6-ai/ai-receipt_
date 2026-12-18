"""Register the Codex stdio adapter with the Windows VS Code extension."""
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from client import HOME
from portable_platforms import atomic, read_settings, vscode_settings


def install():
    from codex_transport import bundled_codex
    if sys.platform != 'win32' or not bundled_codex():
        return None
    target = HOME / 'codex-adapter' / 'ai-receipt-codex.exe'
    path = vscode_settings()
    key = 'chatgpt.cliExecutable'
    settings = read_settings(path)
    if settings.get(key) not in (None, str(target)):
        raise ValueError('Codex already has a custom executable configured.')
    target.parent.mkdir(parents=True, exist_ok=True)
    if getattr(sys, 'frozen', False):
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temp:
            with open(sys.executable, 'rb') as src:
                shutil.copyfileobj(src, temp)
        os.replace(temp.name, target)
    else:
        from pip._vendor.distlib.scripts import WRAPPERS
        python = Path(sys.executable).with_name('python.exe')
        entry = ('import sys\nsys.path.insert(0, ' + repr(str(Path(__file__).resolve().parent)) +
                 ')\nfrom codex_transport import main\nraise SystemExit(main(sys.argv[1:]))\n')
        zip_data = io.BytesIO()
        with zipfile.ZipFile(zip_data, 'w') as archive:
            archive.writestr('__main__.py', entry)
        atomic(target, WRAPPERS['t64.exe'] + f'#!"{python}" -I\n'.encode() + zip_data.getvalue())
    if settings.get(key) == str(target):
        return None
    original = path.read_bytes() if path.exists() else None
    data = original.decode('utf-8-sig') if original else '{}'
    if key in settings:
        from portable_platforms import write_settings
        settings[key] = str(target)
        return write_settings(path, settings)
    # Locate the opening brace outside any leading JSONC comments.
    import re
    opening = re.match(r'(?:\s+|//[^\n]*(?:\n|$)|/\*[\s\S]*?\*/)*\{', data)
    if not opening:
        raise ValueError('Cannot locate the VS Code settings object.')
    idx = opening.end()
    changed = (data[:idx] + '\n  ' + json.dumps(key) + ': ' + json.dumps(str(target)) +
               (',' if settings else '') + '\n' + data[idx:]).encode()
    backup = None
    if original is not None:
        backup = path.with_name(path.name + '.ai-receipt-backup-' + str(time.time_ns()))
        atomic(backup, original)
    atomic(path, changed)
    return dict(path=str(path), backup=str(backup) if backup else None,
                hash=hashlib.sha256(changed).hexdigest())

"""Explicit platform adapters; no provider login credentials or prompt proxy."""
import json, os, shutil, sys, time, tempfile, hashlib
from pathlib import Path
from jsonc import jsonc
from local_agents import discover
from runtime_command import command as runtime_command

PLATFORMS={
 'vscode': ('GitHub Copilot (VS Code)', 'Native traces + existing Copilot optimisation hooks'),
 'copilot': ('GitHub Copilot CLI', 'Usage + optional copy-only suggestions (original prompt still runs)'),
 'claude': ('Claude Code', 'Local usage records; optional prompt review hook'),
 'codex': ('OpenAI Codex CLI', 'Usage + optional prompt review. Review and trust via /hooks in Codex CLI.'),
 'gemini': ('Gemini CLI', 'Native trace mapping (experimental); optional prompt review hook'),
 'cursor': ('Cursor', 'Tool activity + optional Agent prompt review'),
}

def detected(home=None):
    home=Path(home or Path.home()); result={}
    for key,(label,desc) in PLATFORMS.items():
        if key=='vscode': found=bool(shutil.which('code') or vscode_settings(home).parent.exists())
        else:
            roots,_,exe=discover(home)[key]
            found=bool(shutil.which(exe) or any(p.exists() for p in roots))
            if key=='gemini': found=found or (home/'.gemini').is_dir()
        result[key]={'label':label,'description':desc,'detected':found}
    return result

def vscode_settings(home=None):
    h=Path(home or Path.home())
    if sys.platform=='win32': return Path(os.environ.get('APPDATA',str(h/'AppData/Roaming')))/'Code/User/settings.json'
    if sys.platform=='darwin': return h/'Library/Application Support/Code/User/settings.json'
    return Path(os.environ.get('XDG_CONFIG_HOME',str(h/'.config')))/'Code/User/settings.json'

def read_settings(path):
    data=jsonc(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    if not isinstance(data,dict):raise ValueError('Expected a JSON object in settings')
    return data

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.receipt-')
    try:
        with os.fdopen(fd,'wb') as f:f.write(data)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def write_settings(path, data):
    old=path.read_bytes() if path.exists() else None
    new=(json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode()
    if old==new:return None
    backup=None
    if old is not None:
        backup=path.with_name(path.name+'.ai-receipt-backup-'+str(time.time_ns()))
        atomic(backup,old)
    atomic(path,new)
    return {'path':str(path),'backup':str(backup) if backup else None,'hash':hashlib.sha256(new).hexdigest()}

def restore(record):
    p=Path(record['path'])
    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=record['hash']:return False
    if record.get('backup'):atomic(p,Path(record['backup']).read_bytes())
    else:p.unlink()
    return True

def configure_vscode(path,base):
    data=read_settings(path)
    # Never put the device bearer token in editor settings. The relay capability is local only.
    for prefix in ('github.copilot.chat.otel.','chat.agentHost.otel.'):
        data.update({prefix+'enabled':True,prefix+'exporterType':'otlp-http',prefix+'otlpEndpoint':base,prefix+'captureContent':False,prefix+'captureIdentity':False})
    data['chat.useHooks']=True
    return write_settings(path,data)

def configure_gemini(path,base):
    data=read_settings(path);t=data.setdefault('telemetry',{})
    if not isinstance(t,dict):raise ValueError('Unexpected Gemini telemetry settings')
    # An existing output file / remote exporter must be reviewed by the user before this call.
    t.pop('outfile',None);t.pop('otlpHeaders',None)
    t.update(enabled=True,target='local',otlpEndpoint=base,otlpProtocol='http',logPrompts=False,useCollector=False,traces=True,useCliAuth=False)
    return write_settings(path,data)

# User-level hooks apply across projects. VS Code has its own workspace installer.
REVIEW_EVENTS = {
    'codex': 'UserPromptSubmit',
    'claude': 'UserPromptSubmit',
    'gemini': 'BeforeAgent',
    'cursor': 'beforeSubmitPrompt',
    'copilot': 'userPromptSubmitted',
}


def review_path(platform):
    home = Path.home()
    return {
        'codex': Path(os.getenv('CODEX_HOME') or home / '.codex') / 'hooks.json',
        'claude': Path(os.getenv('CLAUDE_CONFIG_DIR') or home / '.claude') / 'settings.json',
        'gemini': home / '.gemini/settings.json',
        'cursor': home / '.cursor/hooks.json',
        'copilot': Path(os.getenv('COPILOT_HOME') or home / '.copilot') / 'hooks/ai-receipt.json',
    }[platform]


def configure_advice(path, platform):
    import shlex
    import subprocess

    if platform not in REVIEW_EVENTS:
        raise ValueError('Unsupported advice platform')
    data = read_settings(path)
    hooks = data.setdefault('hooks', {})
    if not isinstance(hooks, dict):
        raise ValueError('Unexpected hooks settings')
    current = hooks.setdefault(REVIEW_EVENTS[platform], [])
    if not isinstance(current, list):
        raise ValueError('Unexpected hook group')
    if platform in ('cursor', 'copilot') and data.setdefault('version', 1) != 1:
        raise ValueError('Unsupported hooks file version')

    # Keep an existing command intact so an upgrade cannot register a second popup.
    args = runtime_command('hook.py', platform)
    if platform == 'copilot':
        # CLI supports direct execution without shell quoting.
        group = {'type': 'command', 'exec': args[0], 'args': args[1:], 'timeoutSec': 65}
    else:
        if sys.platform == 'win32':
            if any(c in ''.join(args) for c in '%!&|<>^$`\r\n'):
                raise ValueError('Unsupported shell characters in runtime path')
            command = subprocess.list2cmdline(args)
        else:
            command = shlex.join(args)
        if platform == 'cursor':
            group = {'command': command, 'timeout': 65}
        else:
            # Gemini measures the timeout in milliseconds.
            entry = {'type': 'command', 'command': command, 'timeout': 65}
            if platform == 'gemini':
                entry.update(name='ai-receipt-prompt-review', timeout=65000)
            group = {'hooks': [entry]}

    previous = json.loads(json.dumps(group).replace('hook.py', 'native_advice.py'))
    if previous in current:
        return None
    if group not in current:
        current.append(group)
    return write_settings(path, data)

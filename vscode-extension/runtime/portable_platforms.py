# ==============================================================================
# File: integration/portable_platforms.py
# Purpose in our project:
#   Provides explicit, per-platform configuration and detection adapters for the
#   portable AI Receipt setup (no provider credentials or prompt proxies).
# Responsibilities:
#   - Detect which supported AI tools/CLIs are installed on the user's machine.
#   - Resolve VS Code's OS-specific settings.json path and parse JSON/JSONC safely.
#   - Write configuration updates atomically with timestamped backups and SHA-256
#     integrity records so uninstall can safely restore original settings.
#   - Configure local OTLP telemetry endpoints for VS Code and Gemini CLI, and
#     install optional prompt-review hooks for Claude Code and Gemini CLI.
# ==============================================================================
"""Explicit platform adapters; no provider login credentials or prompt proxy."""
# Standard library modules for JSON handling, OS/env paths, executable lookup, platform checks, timestamps, atomic temp files, and SHA-256 hashing.
import json, os, shutil, sys, time, tempfile, hashlib
# Path provides clean, cross-platform filesystem path operations.
from pathlib import Path
# jsonc parses VS Code's JSON-with-comments/trailing-commas settings files safely.
from jsonc import jsonc
# discover returns local log-root paths, filename patterns, and CLI executable names for each supported agent.
from local_agents import discover
# runtime_command builds the portable Python argv needed to invoke a helper script like native_advice.py.
from runtime_command import command as runtime_command

# Registry of supported AI platforms mapped to (display label, capability description) for setup UI and detection.
PLATFORMS={
 # VS Code Copilot uses native OTLP traces plus optional workspace hooks.
 'vscode': ('GitHub Copilot (VS Code)', 'Native traces + existing Copilot optimisation hooks'),
 # Copilot CLI exposes local session/usage records for read-only monitoring.
 'copilot': ('GitHub Copilot CLI', 'Local usage records; monitoring only'),
 # Claude Code provides local usage records and supports an optional UserPromptSubmit review hook.
 'claude': ('Claude Code', 'Local usage records; optional prompt review hook'),
 # OpenAI Codex CLI exposes cumulative local usage records for read-only monitoring.
 'codex': ('OpenAI Codex CLI', 'Local cumulative usage records; monitoring only'),
 # Gemini CLI supports experimental native OTLP traces and an optional BeforeAgent prompt review hook.
 'gemini': ('Gemini CLI', 'Native trace mapping (experimental); optional prompt review hook'),
 # Cursor provides local tool activity logs; full token/cost fields are not guaranteed.
 'cursor': ('Cursor', 'Local tool activity only; token/cost coverage not guaranteed'),
}

# Detect which supported AI platforms appear installed on this machine (checks CLIs and config directories).
def detected(home=None):
    # Normalize home to a Path (defaulting to the current user's home directory) and initialize the output mapping.
    home=Path(home or Path.home()); result={}
    # Inspect each supported platform key along with its human-readable label and description.
    for key,(label,desc) in PLATFORMS.items():
        # For VS Code, consider it detected if the `code` CLI is on PATH or its User settings folder exists.
        if key=='vscode': found=bool(shutil.which('code') or vscode_settings(home).parent.exists())
        # For all other CLI/editor platforms, look up their discovery definition from local_agents.
        else:
            # Unpack the local log root directories and expected CLI executable name (ignoring the file pattern).
            roots,_,exe=discover(home)[key]
            # Mark detected if the CLI executable is on PATH or any known local data root directory exists.
            found=bool(shutil.which(exe) or any(p.exists() for p in roots))
            # Gemini CLI may also have a ~/.gemini config folder even before logs or PATH entries exist.
            if key=='gemini': found=found or (home/'.gemini').is_dir()
        # Store the platform metadata and boolean detection flag in the returned dictionary.
        result[key]={'label':label,'description':desc,'detected':found}
    # Return the complete per-platform detection summary.
    return result

# Resolve the OS-specific location of VS Code's user-level settings.json file.
def vscode_settings(home=None):
    # Default to the active user's home directory when no explicit test home is supplied.
    h=Path(home or Path.home())
    # On Windows, VS Code stores User settings under %APPDATA%\Code\User\settings.json.
    if sys.platform=='win32': return Path(os.environ.get('APPDATA',str(h/'AppData/Roaming')))/'Code/User/settings.json'
    # On macOS, VS Code stores User settings under ~/Library/Application Support/Code/User/settings.json.
    if sys.platform=='darwin': return h/'Library/Application Support/Code/User/settings.json'
    # On Linux/POSIX, respect XDG_CONFIG_HOME (falling back to ~/.config) for Code/User/settings.json.
    return Path(os.environ.get('XDG_CONFIG_HOME',str(h/'.config')))/'Code/User/settings.json'

# Read and parse a JSON/JSONC settings file into a Python dict, returning {} if the file does not yet exist.
def read_settings(path):
    # Parse existing text using utf-8-sig (stripping any UTF-8 BOM) via the JSONC parser, or start with an empty dict.
    data=jsonc(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    # Guard against malformed settings whose root JSON value is a list or primitive instead of an object.
    if not isinstance(data,dict):raise ValueError('Expected a JSON object in settings')
    # Return the parsed settings dictionary.
    return data

# Atomically write raw bytes to `path` using a same-directory temporary file and os.replace.
def atomic(path,data):
    # Ensure the target parent directory exists before creating the temporary file inside it.
    path.parent.mkdir(parents=True,exist_ok=True)
    # Create a secure temporary file in the same directory so os.replace stays atomic on the same filesystem.
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.receipt-')
    # Write the payload and swap it into place, always removing any leftover temp file if an error occurs.
    try:
        # Wrap the file descriptor in a binary file object, write all bytes, and close it cleanly.
        with os.fdopen(fd,'wb') as f:f.write(data)
        # Atomically replace the destination file with the newly written temporary file.
        os.replace(tmp,path)
    # Clean up the temporary file if writing or replacing raised an exception before completion.
    finally:
        # Only unlink if the temp path still exists (after a successful os.replace it has moved).
        if os.path.exists(tmp):os.unlink(tmp)

# Serialize and write updated settings JSON with an automatic backup and SHA-256 receipt for safe uninstall.
def write_settings(path, data):
    # Read the current raw file bytes if the file exists so we can detect no-op writes and create a backup.
    old=path.read_bytes() if path.exists() else None
    # Format the updated dictionary as pretty UTF-8 JSON with a trailing newline.
    new=(json.dumps(data,indent=2,ensure_ascii=False)+'\n').encode()
    # Skip writing and backing up if the serialized bytes are already identical.
    if old==new:return None
    # Initialize backup path to None in case the settings file is being created for the first time.
    backup=None
    # If an earlier file existed, save an exact byte-for-byte backup before overwriting it.
    if old is not None:
        # Generate a unique backup filename using a nanosecond timestamp so prior backups are never clobbered.
        backup=path.with_name(path.name+'.ai-receipt-backup-'+str(time.time_ns()))
        # Write the original bytes atomically to the backup path.
        atomic(backup,old)
    # Atomically write the new settings JSON to the target path.
    atomic(path,new)
    # Return a metadata record (path, backup path, and SHA-256 hash of what we wrote) for safe restore later.
    return {'path':str(path),'backup':str(backup) if backup else None,'hash':hashlib.sha256(new).hexdigest()}

# Safely revert a settings file using a record returned by write_settings, only if untouched since setup.
def restore(record):
    # Convert the stored path string back into a Path object.
    p=Path(record['path'])
    # Refuse to overwrite or delete if the file is missing or its SHA-256 hash shows the user edited it later.
    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest()!=record['hash']:return False
    # If a backup existed prior to setup, atomically restore the original backup bytes.
    if record.get('backup'):atomic(p,Path(record['backup']).read_bytes())
    # Otherwise setup created this file from scratch, so remove it cleanly.
    else:p.unlink()
    # Signal that restoration succeeded.
    return True

# Configure VS Code user settings to export local OTLP HTTP telemetry to the local AI Receipt relay.
def configure_vscode(path,base):
    # Load existing VS Code settings (preserving unrelated keys).
    data=read_settings(path)
    # Never put the device bearer token in editor settings. The relay capability is local only.
    # Enable both Copilot Chat and Agent Host OTLP telemetry namespaces without capturing prompt content or identity.
    for prefix in ('github.copilot.chat.otel.','chat.agentHost.otel.'):
        # Point the OTLP HTTP exporter to our localhost relay `base` and disable content/identity capture.
        data.update({prefix+'enabled':True,prefix+'exporterType':'otlp-http',prefix+'otlpEndpoint':base,prefix+'captureContent':False,prefix+'captureIdentity':False})
    # Enable VS Code workspace chat hooks so optional AI Receipt workspace hooks can execute.
    data['chat.useHooks']=True
    # Persist changes atomically with backup metadata and return the restore record.
    return write_settings(path,data)

# Configure Gemini CLI settings.json to send local OTLP HTTP trace spans to our local relay.
def configure_gemini(path,base):
    # Read existing Gemini settings and ensure the `telemetry` subsection is a dictionary.
    data=read_settings(path);t=data.setdefault('telemetry',{})
    # Fail loudly if `telemetry` has an unexpected non-dict type so we do not corrupt user config.
    if not isinstance(t,dict):raise ValueError('Unexpected Gemini telemetry settings')
    # An existing output file / remote exporter must be reviewed by the user before this call.
    # Remove any local outfile or custom OTLP headers that could conflict with our local HTTP relay.
    t.pop('outfile',None);t.pop('otlpHeaders',None)
    # Enable local OTLP HTTP traces while explicitly disabling prompt logging, external collector, and CLI auth.
    t.update(enabled=True,target='local',otlpEndpoint=base,otlpProtocol='http',logPrompts=False,useCollector=False,traces=True,useCliAuth=False)
    # Save updated settings with backup tracking and return the restore record.
    return write_settings(path,data)

# Register an optional prompt-review command hook in Claude Code or Gemini CLI settings.
def configure_advice(path,platform):
    # Import shell-quoting helpers lazily since only hook configuration needs them.
    import shlex,subprocess
    # Restrict hook installation to the two CLI platforms whose hook schemas this function supports.
    if platform not in ('claude','gemini'):raise ValueError('Unsupported advice platform')
    # Read existing settings and ensure the top-level `hooks` object is a dictionary.
    data=read_settings(path);hooks=data.setdefault('hooks',{})
    # Guard against malformed `hooks` configuration in the target settings file.
    if not isinstance(hooks,dict):raise ValueError('Unexpected hooks settings')
    # Select the platform-specific lifecycle event fired right before a user prompt is submitted.
    event='UserPromptSubmit' if platform=='claude' else 'BeforeAgent'
    # Build the platform-agnostic Python command arguments to invoke native_advice.py for this platform.
    args=runtime_command('native_advice.py',platform)
    # Format the command string safely according to the host operating system's shell rules.
    if sys.platform=='win32':
        # Reject shell metacharacters in paths instead of relying on cmd expansion.
        if any(c in ''.join(args) for c in '%!&|<>^\r\n'):raise ValueError('Unsupported shell characters in runtime path')
        # Quote the argument list into a Windows command line string safely.
        command=subprocess.list2cmdline(args)
    # On POSIX platforms, use shlex.join for safe shell quoting.
    else:command=shlex.join(args)
    # Construct the hook entry (Claude expects seconds, whereas Gemini expects milliseconds for timeout).
    entry={'type':'command','command':command,'timeout':60 if platform=='claude' else 60000}
    # Gemini hooks require/support a descriptive `name` field to identify our prompt-review hook.
    if platform=='gemini':entry['name']='ai-receipt-prompt-review'
    # Wrap the hook entry in the hook-group object expected by Claude/Gemini settings schemas.
    group={'hooks':[entry]}
    # Retrieve or initialize the list of hook groups registered for this lifecycle event.
    current=hooks.setdefault(event,[])
    # Ensure the event hook list is actually a JSON array before appending.
    if not isinstance(current,list):raise ValueError('Unexpected hook group')
    # Append our hook group idempotently so re-running setup does not create duplicates.
    if group not in current:current.append(group)
    # Write the updated settings atomically with backup tracking and return the restore record.
    return write_settings(path,data)

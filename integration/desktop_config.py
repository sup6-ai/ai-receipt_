# ==============================================================================
# File: integration/desktop_config.py
# Role in project: Transactional configuration and background helper manager for
#                  the AI Receipt desktop setup application.
# Responsibilities:
#   1. Manage the local telemetry relay helper (`portable_worker.py`): probe its
#      health endpoint, launch it detached, and optionally write/remove a
#      Windows Startup `.cmd` launcher.
#   2. Atomically configure selected AI tools (VS Code settings + workspace hook,
#      Gemini OTLP settings, Claude/Gemini advice hooks, and Cursor baselines)
#      while recording reversible backup metadata.
#   3. Roll back modified settings safely if setup fails or the user disconnects,
#      tracking any unresolved files without overwriting user edits.
#   4. Disconnect and revoke device sessions on the backend while guarding
#      against cross-account interference.
# ==============================================================================
"""Configuration transaction and helper lifecycle for the setup app."""
# Import standard hashing, JSON, OS, cryptographic tokens, subprocess spawning, sys, timing, and urllib modules.
import hashlib,json,os,secrets,subprocess,sys,time,urllib.request,urllib.error
# Import `Path` for manipulating config, hook, and Windows Startup file paths.
from pathlib import Path
# Import local device config paths, persistence helpers, and authenticated backend `request`.
from client import HOME,CONFIG,load,save,request
# Import supported platform descriptors, settings patchers, atomic writer, and backup restorer.
from portable_platforms import PLATFORMS,vscode_settings,configure_vscode,configure_gemini,configure_advice,restore,atomic
# Import workspace hook installer for VS Code Copilot hooks.
from install_hooks import install
# Import ephemeral localhost port reservation helper for the local telemetry relay.
from extension_bridge import reserve_port
# Import local agent discovery and file enumeration helpers (used for Cursor baseline hashing).
from local_agents import discover,files
# Import command builder that resolves Python/PyInstaller launch arguments for helper scripts.
from runtime_command import command


# Return the Windows Startup folder `.cmd` path for auto-starting the local telemetry helper, or None off Windows.
def startup_path():
    # Build the Startup script path from `%APPDATA%` on Windows; other OSes do not use Startup `.cmd` files.
    return Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/Startup/AI-Receipt-Helper.cmd' if sys.platform=='win32' else None

# Probe the local telemetry helper's `/health` endpoint on loopback (bypassing proxies) and return True if healthy.
def helper_health(cfg,timeout=0.7):
    # Return False immediately if the relay port or secret relay key has not been configured yet.
    if not cfg.get('relay_port') or not cfg.get('relay_key'):return False
    # Attempt to reach the helper's local HTTP health endpoint and verify its identifying JSON response.
    try:
        # Construct the loopback URL keyed by `relay_key` so only our paired helper matches.
        url=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}/health"
        # Open the URL with an empty `ProxyHandler({})` so corporate/system proxies never intercept localhost traffic.
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url,timeout=timeout) as r:
            # Confirm the JSON payload explicitly identifies this service as `'ai-receipt'`.
            return json.load(r).get('relay')=='ai-receipt'
    # Treat any connection refusal, timeout, or malformed JSON as the helper not running yet.
    except Exception:return False

# Ensure the background telemetry helper (`portable_worker.py`) is running and update the Windows Startup script.
def start_helper(cfg,autostart):
    # Resolve the executable + script/subcommand argument list needed to launch `portable_worker.py`.
    args=command('portable_worker.py')
    # Only spawn a new helper process if one is not already answering health checks for this config.
    if not helper_health(cfg):
        # Detach the helper with no console window on Windows, or in a new session on POSIX systems.
        options={'creationflags':subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS} if sys.platform=='win32' else {'start_new_session':True}
        # Spawn the helper silently with stdio redirected and PyInstaller's env reset flag set for clean child execution.
        subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=dict(os.environ,PYINSTALLER_RESET_ENVIRONMENT='1'),**options)
        # Poll up to 60 times (15 seconds total at 0.25s intervals) until the helper passes its health check.
        for _ in range(60):
            # Stop polling as soon as the helper answers `/health`.
            if helper_health(cfg):break
            # Wait 250 ms before the next health-check attempt.
            time.sleep(.25)
        # Raise a user-facing error if the loop finished without the helper becoming healthy.
        else:raise ValueError('Local telemetry helper could not start. Disconnect and retry.')
    # Check if this platform uses a Windows Startup script path.
    p=startup_path()
    # Manage the Startup `.cmd` file only when on Windows.
    if p:
        # Write or refresh the Startup launcher when auto-start is enabled.
        if autostart:
            # Reject shell metacharacters or newlines in launch arguments to prevent command injection inside the `.cmd` batch file.
            if any(c in ''.join(args) for c in '%!&|<>^\r\n'):raise ValueError('Unsupported startup path characters')
            # Copy the launch command list so we can swap `python.exe` for windowless `pythonw.exe` if available.
            startup_args=args.copy()
            # Inspect the first argument (the Python executable path).
            exe=Path(startup_args[0])
            # Prefer `pythonw.exe` when present alongside `python.exe` so Windows login does not flash a terminal window.
            if exe.name.lower()=='python.exe' and exe.with_name('pythonw.exe').exists():startup_args[0]=str(exe.with_name('pythonw.exe'))
            # Atomically write a minimal `@echo off` Startup script that launches the helper minimized.
            atomic(p,('@echo off\r\nstart "" /min '+subprocess.list2cmdline(startup_args)+'\r\n').encode())
        # Remove any existing Startup launcher when auto-start is disabled.
        else:p.unlink(missing_ok=True)


# Revert all recorded desktop/tool configuration changes in reverse order and reset setup flags in `cfg`.
def rollback(cfg):
    # Disable collection first; leave user edits alone rather than restoring over them.
    # Mark `portable_active` False and persist immediately so the helper stops telemetry right away.
    cfg['portable_active']=False;save(cfg)
    # Locate the Windows Startup script path if on Windows.
    p=startup_path()
    # Delete the Startup script so the helper does not re-launch on next login.
    if p:p.unlink(missing_ok=True)
    # Track any recorded file changes that could not be automatically restored (e.g., user modified them).
    unresolved=[]
    # Walk recorded configuration changes in reverse chronological order so dependent changes unwind cleanly.
    for rec in reversed(cfg.get('portable_settings',[])):
        # Attempt to restore each backed-up/patched file, catching OS errors if a file is locked or missing.
        try:
            # Keep records that `restore()` declined to overwrite (for example because hashes no longer matched).
            if not restore(rec):unresolved.append(rec)
        # Preserve the record as unresolved if restoring raised an `OSError`.
        except OSError:unresolved.append(rec)
    # Keep only unresolved records (in original chronological order) and clear the pending setup flag.
    cfg['portable_settings']=list(reversed(unresolved));cfg['portable_pending']=False
    # Clear active readers, advice targets, and relay credentials so the local relay endpoint is invalidated.
    cfg['portable_readers']=[];cfg['portable_advice']=[];cfg['relay_key']=None;cfg['relay_port']=None
    # Reset all feature consent and cache policy flags back to False.
    cfg['auto_share_answers']=cfg['cache_enabled']=cfg['auto_cache']=cfg['repo_index']=cfg['routing_consent']=cfg['compression_consent']=cfg['matching_consent']=cfg['cache_policy_v2']=False
    # Save the rolled-back state to `device.json`.
    save(cfg)
    # Return any unresolved records so the caller/UI can warn the user to inspect backups manually.
    return unresolved


# Validate options, record consent flags, patch selected AI tool configs transactionally, and start the helper.
def configure(cfg,selection,workspace,mode,cache,repo,routing,advice,autostart,compression=False,matching=False,auto_share=False):
    # Deduplicate the selected tool keys while preserving user selection order.
    selection=list(dict.fromkeys(selection))
    # Require at least one valid supported platform key from `PLATFORMS`.
    if not selection or any(s not in PLATFORMS for s in selection):raise ValueError('Select at least one supported AI application.')
    # Refuse to layer a new setup over an active or partially configured setup; the user must disconnect first.
    if cfg.get('portable_active') or cfg.get('portable_settings'):raise ValueError('Disconnect the previous setup before changing tools.')
    # Verify with the backend that the device token is still an active `'device'` session belonging to the paired user.
    me=request('/api/me',config=cfg,timeout=8)
    # Reject stale or mismatched user sessions before modifying any local tool files.
    if me.get('session_kind')!='device' or me.get('id')!=cfg['user']['id']:raise ValueError('Device authorisation no longer valid. Disconnect and sign in again.')
    # Resolve the trusted workspace directory path if one was provided.
    root=Path(workspace).resolve() if workspace else None
    # Confirm that any provided workspace path actually exists as a directory on disk.
    if root and not root.is_dir():raise ValueError('Choose an existing trusted workspace folder.')
    # Validate the VS Code Copilot hook mode against the three supported harness modes.
    if mode not in ('legacy','transform','observe'):raise ValueError('Unsupported Copilot harness')
    # If Gemini is selected, verify early that the OpenTelemetry protobuf dependency is installed for trace decoding.
    if 'gemini' in selection:
        # Attempt to import the OTLP trace protobuf message class needed by Gemini telemetry parsing.
        try:from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        # Surface a clear message telling the user to use the built installer or install developer deps.
        except ImportError:raise ValueError('Gemini telemetry requires the bundled protobuf dependency. Use the built installer or install the developer dependency.')
    # Initialize pending setup state, fresh relay port/key, and workspace/consent flags before patching any files.
    cfg.update(portable_active=False,portable_pending=True,portable_readers=[],portable_advice=[],portable_since=time.time(),portable_settings=[],relay_port=reserve_port(),relay_key=secrets.token_urlsafe(32),cache_policy_v2=bool(cache and root and 'vscode' in selection),cache_enabled=bool(cache and root and 'vscode' in selection),auto_cache=bool(cache and root and 'vscode' in selection),repo_index=bool(repo and root and 'vscode' in selection),routing_consent=bool(routing and root and 'vscode' in selection),semantic=False,compression_consent=bool(compression),matching_consent=bool(matching),auto_share_answers=bool(auto_share and cache and matching and root and 'vscode' in selection),answer_policy_v3=True)
    # Persist the pending state and relay credentials before making external tool edits so crashes remain recoverable.
    save(cfg)
    # Helper closure to append a backup/hash record to `portable_settings` and save immediately after each file edit.
    def record(rec):
        # Only record non-None changes (e.g., when a tool config actually changed) and persist right away.
        if rec:cfg['portable_settings'].append(rec);save(cfg)
    # Compute the base local HTTP relay URL used by VS Code and Gemini telemetry hooks/settings.
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    # Apply each tool configuration step inside a try block so any failure triggers a clean rollback.
    try:
        # Iterate through each selected AI tool key to configure readers, settings, or hooks.
        for key in selection:
            # Register log-reading agents (`copilot`, `claude`, `codex`, `cursor`) in `portable_readers`.
            if key in ('copilot','claude','codex','cursor'):
                # Add this tool key so `portable_worker.py` polls its local session logs.
                cfg['portable_readers'].append(key)
                # For Cursor, snapshot hashed paths of existing session files so only new/changed activity is tracked.
                if key=='cursor':
                    # Discover Cursor roots/patterns and store SHA-256 hashes of resolved existing file paths as a baseline.
                    roots,pattern,_=discover()['cursor'];cfg['cursor_baseline']=[hashlib.sha256(str(p.resolve()).encode()).hexdigest() for p in files(roots,pattern)]
            # Configure VS Code user settings and (if a workspace was supplied) the `.github/hooks/ai-receipt.json` hook.
            if key=='vscode':
                # Patch VS Code's `settings.json` with our relay endpoint and record the reversible diff/backup.
                record(configure_vscode(vscode_settings(),base))
                # Install the workspace Copilot hook only when the user specified a trusted workspace root.
                if root:
                    # Target path for the repository's Copilot hook manifest and optional pre-existing backup path.
                    path=root/'.github/hooks/ai-receipt.json';backup=None
                    # Back up any existing `ai-receipt.json` with a nanosecond timestamp before installing the new hook.
                    if path.exists():
                        # Move the pre-existing hook file aside so `install()` can write cleanly and rollback can restore it.
                        backup=path.with_name(path.name+'.backup-'+str(time.time_ns()));path.rename(backup)
                    # Install the hook in the requested harness mode, restoring the backup immediately if `install()` fails.
                    try:result=install(root,mode=='legacy',mode=='transform',explicit_mode=True)
                    # Restore the pre-existing hook file on install failure before re-raising to trigger full rollback.
                    except Exception:
                        # Put the backup back only if `install()` did not leave a file at `path`.
                        if backup and not path.exists():backup.rename(path)
                        # Propagate the failure to the outer transactional rollback handler.
                        raise
                    # Record the installed hook path, optional backup path, and SHA-256 hash so disconnect can verify before removing.
                    record({'path':str(result),'backup':str(backup) if backup else None,'hash':hashlib.sha256(result.read_bytes()).hexdigest()})
            # Configure Gemini CLI `settings.json` to emit OTLP traces to our local relay URL.
            if key=='gemini':record(configure_gemini(Path.home()/'.gemini/settings.json',base))
            # If advisory hooks were opted into for Claude or Gemini, patch their `settings.json` files accordingly.
            if key in ('claude','gemini') and advice:
                # Honor `CLAUDE_CONFIG_DIR` for Claude or default to `~/.claude` / `~/.gemini`.
                parent=Path(os.getenv('CLAUDE_CONFIG_DIR',str(Path.home()/'.claude'))) if key=='claude' else Path.home()/'.gemini'
                # Install the advice hook config, record it for rollback, and register the tool in `portable_advice`.
                record(configure_advice(parent/'settings.json',key));cfg['portable_advice'].append(key)
        # Mark configuration active and no longer pending, store selected tools and autostart preference, and persist.
        cfg['portable_active']=True;cfg['portable_pending']=False;cfg['portable_selected']=selection;cfg['portable_autostart']=autostart;save(cfg)
        # Launch the background telemetry helper and update the Windows Startup script as requested.
        start_helper(cfg,autostart)
    # Roll back all applied changes if any configuration step or helper startup failed.
    except Exception:
        # Attempt to revert every recorded edit and stop any partial state.
        unresolved=rollback(cfg)
        # Warn the user if some files could not be automatically restored so they can inspect backups.
        if unresolved:raise ValueError('Configuration failed and some settings changed during setup. Review the backups before retrying.')
        # Otherwise re-raise the original exception so the UI displays its friendly error message.
        raise
    # Return the updated active configuration dictionary.
    return cfg


# Roll back local tool configs, attempt server-side token revocation, and remove `device.json` if fully clean.
def disconnect(cfg):
    # A window opened by account A must never remove account B's configuration.
    # Verify `device.json` still exists and holds the same token as the window's `cfg` before touching anything.
    if not CONFIG.exists() or load().get("token") != cfg.get("token"):
        # Abort silently with no unresolved items and `revoked=False` if another account owns `device.json`.
        return [],False
    # Reload the authoritative on-disk config before rolling back.
    cfg=load()
    # Revert all local tool settings and Startup scripts recorded in `cfg`.
    unresolved=rollback(cfg)
    # Ask the backend to revoke the device token via `/api/logout`; treat HTTP 401 as already revoked.
    try:request('/api/logout',{},cfg,timeout=8);revoked=True
    # An HTTP 401 means the server had already revoked/expired this token, which still counts as revoked.
    except urllib.error.HTTPError as e:revoked=e.code==401
    # Network or server errors mean we could not confirm revocation with the server.
    except Exception:revoked=False
    # Preserve unresolved restoration metadata if any file could not be restored, otherwise delete `device.json`.
    if unresolved:
        # Keep only the unresolved settings list with `portable_active=False` so a retry or manual inspection knows what remains.
        save({"portable_settings":cfg["portable_settings"], "portable_active":False})
    # Remove `device.json` completely when every local change was cleanly rolled back.
    else:CONFIG.unlink(missing_ok=True)
    # Return `(unresolved_records, server_revoked_bool)` to the caller.
    return unresolved,revoked

# Check with `/api/me` whether the current device token has been revoked (HTTP 401) by the server.
def revoked(cfg):
    # Query `/api/me` using the current device config to see if the session is still accepted.
    try:
        # Send a lightweight authenticated check with a 5-second timeout.
        request("/api/me",config=cfg,timeout=5)
    # Inspect HTTP error responses to detect explicit unauthorized (`401`) revocation.
    except urllib.error.HTTPError as exc:
        # Return True strictly when the server responds with HTTP 401 Unauthorized.
        return exc.code==401
    # Ignore transient network/parse errors so offline moments do not falsely look like revocation.
    except (OSError,ValueError):
        # Leave revocation status as False when the server simply cannot be reached.
        pass
    # Return False when `/api/me` succeeded or failed only due to connectivity/non-401 errors.
    return False

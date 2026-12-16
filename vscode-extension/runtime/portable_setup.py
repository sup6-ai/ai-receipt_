# ==============================================================================
# File: integration/portable_setup.py
# Purpose in our project:
#   Provides the interactive CLI installer/uninstaller for the portable (non-
#   extension) AI Receipt deployment across VS Code, Copilot CLI, Claude Code,
#   Codex CLI, Gemini CLI, and Cursor.
# Responsibilities:
#   - Enrol this device with the AI Receipt server using a one-time connection
#     ticket and browser approval (PKCE-style verifier/challenge exchange).
#   - Copy the portable runtime into a stable per-user directory (`RUNTIME`)
#     so hook commands remain valid even if the downloaded archive is removed.
#   - Interactively gather user consent, configure selected AI tool adapters,
#     record settings backups, and start/health-check the background helper.
#   - Support `connect`, `check`, `start`, and `disconnect` (cleanly restoring
#     settings backups and logging out the device session).
# ==============================================================================
"""One-time installer for installed AI tools. Browser approval, no manual code.
No VS Code extension required. Run as the developer, never as administrator.
"""
# Standard library modules for CLI flags, Base64/SHA-256 PKCE proof, JSON, OS/env, CSPRNG tokens, file copying, hostname, subprocesses, sys, timing, and HTTP requests.
import argparse,base64,hashlib,json,os,secrets,shutil,socket,subprocess,sys,time,urllib.error,urllib.request
# Path for cross-platform filesystem paths.
from pathlib import Path
# Core client config paths, persistence helpers, authenticated HTTP request wrapper, and server URL validator.
from client import CONFIG,HOME,load,save,request,validate_url
# Platform registry, tool detection, settings writers, restore logic, and atomic file writer.
from portable_platforms import PLATFORMS,detected,vscode_settings,configure_vscode,configure_gemini,configure_advice,restore,atomic
# Discovery definitions and file enumeration used to snapshot Cursor's pre-setup log baseline.
from local_agents import discover,files
# Workspace hook installer used when the user opts into Copilot hooks inside a trusted VS Code workspace.
from install_hooks import install

# Stable per-user directory where portable runtime scripts are copied so hooks keep working after deleting the setup ZIP.
RUNTIME=HOME/'portable-runtime'

# Prompt the user for an explicit yes/no confirmation, defaulting to False unless they type 'y'.
def yes(prompt):return input(prompt+' [y/N] ').strip().lower()=='y'
# Derive a URL-safe Base64 SHA-256 challenge (without '=' padding) from a secret verifier for device pairing.
def proof(v):return base64.urlsafe_b64encode(hashlib.sha256(v.encode('ascii')).digest()).decode().rstrip('=')
# Pair this machine with the AI Receipt backend using a one-time ticket and browser approval.
def enrol(ticket):
    # Validate the server URL from connection.json and extract the pairing request ID (`rid`).
    url=validate_url(ticket['server']);rid=ticket['id']
    # Confirm with the user that they recognize the target AI Receipt dashboard URL before claiming the ticket.
    if not yes('Connect to '+url+'? Verify this is your AI Receipt dashboard'):raise ValueError('Cancelled')
    # Generate a fresh secret verifier, hash it into a challenge, and prepare a minimal unauthenticated config dict.
    verifier=secrets.token_urlsafe(48);challenge=proof(verifier);cfg={'url':url}
    # Claim the pairing ticket on the server, attaching our challenge and machine hostname (capped at 100 chars).
    request('/api/connect/'+rid+'/claim',{'ticket':ticket['ticket'],'challenge':challenge,'label':socket.gethostname()[:100]},cfg,timeout=10)
    # Display the 8-character verification code so the user can verify and approve the device in the browser tab.
    print('Approve this device in the ORIGINAL dashboard tab. Verification:',challenge[:8],flush=True)
    # Cap polling at 5 minutes (300 seconds) or the ticket's own expiration timestamp, whichever comes first.
    deadline=min(time.time()+300,ticket['expires'])
    # Poll the exchange endpoint every 2 seconds until the user approves in the browser or the deadline passes.
    while time.time()<deadline:
        # Submit the secret verifier to prove we are the same client that sent the challenge.
        res=request('/api/connect/'+rid+'/exchange',{'verifier':verifier},cfg,timeout=10)
        # Once the server marks the connection 'paired', return the request ID, server URL, and device bearer token.
        if res.get('state')=='paired':return rid,url,res['token']
        # Wait 2 seconds before the next poll to avoid hammering the backend.
        time.sleep(2)
    # Abort with a clear message if the ticket timed out before browser approval completed.
    raise ValueError('Connection expired. Download a new setup package.')

# Return the Windows Startup folder batch path for optional sign-in autostart, or None on non-Windows OSes.
def startup_path():
    # Automatic Startup-folder .cmd registration is implemented only for Windows.
    if sys.platform!='win32':return None
    # Build the path inside the current user's Windows Start Menu Startup directory.
    return Path(os.environ['APPDATA'])/'Microsoft/Windows/Start Menu/Programs/Startup/AI-Receipt-Helper.cmd'

# Launch the background telemetry helper process and wait until its local /health endpoint responds.
def start_helper(cfg,autostart=False):
    # Refuse to start the helper if portable mode is not currently marked active in config.
    if not cfg.get('portable_active'):raise ValueError('Portable setup not active')
    # Point to the installed copy of portable_worker.py inside the stable RUNTIME directory.
    script=RUNTIME/'portable_worker.py'
    # On Windows, prefer windowless pythonw.exe and optionally install a Startup-folder launcher script.
    if sys.platform=='win32':
        # Look for pythonw.exe alongside the running Python interpreter so no console window flashes.
        exe=Path(sys.executable).with_name('pythonw.exe')
        # Fall back to sys.executable if pythonw.exe is not present in that Python installation.
        if not exe.is_file():exe=Path(sys.executable)
        # Reject characters that could trigger cmd.exe variable/delayed expansion or command injection in the .cmd file.
        if any(x in str(exe)+str(script) for x in '%!\r\n'):raise ValueError('Unsupported runtime path')
        # If the user opted into Windows sign-in autostart, write the Startup .cmd launcher atomically.
        if autostart:
            # Resolve the Startup script path and write a minimal `@echo off` detached start command.
            p=startup_path();atomic(p,('@echo off\r\nstart "" "'+str(exe)+'" "'+str(script)+'"\r\n').encode())
        # Spawn the worker detached with no console window and discarded stdio streams.
        subprocess.Popen([str(exe),str(script)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW|subprocess.DETACHED_PROCESS)
    # On macOS/Linux, start the worker in its own session so closing the terminal does not kill it.
    else:
        # Inform non-Windows users that login autostart must be configured manually if requested.
        if autostart:print('Automatic login startup is not configured on this operating system.')
        # Spawn the background worker detached from the controlling terminal session.
        subprocess.Popen([sys.executable,str(script)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    # Construct the authenticated local relay URL using the reserved port and secret relay key.
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    # Poll the local relay health endpoint for up to 5 seconds (25 * 0.2s) to confirm startup succeeded.
    for _ in range(25):
        # Attempt a quick HTTP GET to /health and verify the JSON identifies our ai-receipt relay.
        try:
            # Open the local health check endpoint with a short 0.5-second timeout.
            with urllib.request.urlopen(base+'/health',timeout=.5) as r:
                # Return immediately once the helper confirms it is serving as 'ai-receipt'.
                if json.load(r).get('relay')=='ai-receipt':return
        # Sleep briefly and retry while the worker is still initializing its HTTP thread.
        except Exception:time.sleep(.2)
    # Raise an error if the background helper never responded within the startup window.
    raise ValueError('Local telemetry helper failed to start. Check port and runtime.')

# Interactively select AI tools, gather opt-in consents, apply platform configs, and start the helper.
def configure(cfg):
    # Import reserve_port lazily so port reservation is only invoked during interactive configuration.
    from extension_bridge import reserve_port
    # Explain what "detected" means before listing tools so the user understands installation vs active connection.
    print('\nAvailable AI tool adapters (detected means installed files or CLI found, not live connection):')
    # Print each supported platform with a 1-based index, label, description, and detection status.
    for i,(key,item) in enumerate(detected().items(),1):print(f"{i}. {item['label']} — {item['description']} — {'detected' if item['detected'] else 'not detected'}")
    # Build an ordered list of platform keys and read the user's comma-separated numeric selection.
    keys=list(PLATFORMS);chosen=input('Select tools by number, separated by commas: ').strip()
    # Convert valid 1-based indices into a deduplicated, order-preserving list of platform keys.
    selection=list(dict.fromkeys(keys[int(n.strip())-1] for n in chosen.split(',') if n.strip().isdigit() and 1<=int(n.strip())<=len(keys)))
    # Abort if the user did not select at least one valid tool number.
    if not selection:raise ValueError('No tools selected')
    # Initialize portable runtime flags, empty reader/advice/settings lists, start timestamp, free relay port, and random relay key.
    cfg.update(portable_active=True,portable_readers=[],portable_advice=[],portable_since=time.time(),portable_settings=[],relay_port=reserve_port(),relay_key=secrets.token_urlsafe(32))
    # Ask for Copilot answer-caching consent only if VS Code was selected (otherwise keep disabled).
    cfg['cache_enabled']=cfg['auto_cache']=yes('Allow local automatic Copilot answer caching for eligible standalone questions?') if 'vscode' in selection else False
    # Ask for local Git repository indexing consent only if VS Code was selected.
    cfg['repo_index']=yes('Allow local Git repository indexing for Copilot?') if 'vscode' in selection else False
    # Ask for model-recommendation routing consent only if VS Code was selected.
    cfg['routing_consent']=yes('Allow eligible non-sensitive prompts to be sent to the backend for model recommendation?') if 'vscode' in selection else False
    # Semantic caching/features stay disabled in this portable setup flow.
    cfg['semantic']=False
    # Build the local OTLP HTTP relay URL that configured tools will send telemetry to.
    base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
    # Configure each selected platform according to its adapter and user consent choices.
    for key in selection:
        # Handle log-based readers (Copilot CLI, Claude Code, Codex CLI, Cursor).
        if key in ('copilot','claude','codex','cursor'):
            # Request explicit consent to read local logs for usage/tool metadata from this point forward.
            if yes('Allow AI Receipt to read '+PLATFORMS[key][0]+' local logs and send only usage/tool metadata from now on?'):
                # Record the agent key so portable_worker.py will scan its logs.
                cfg['portable_readers'].append(key)
                # For Cursor, snapshot SHA-256 hashes of existing log paths so historical files are skipped.
                if key=='cursor':
                    # Enumerate existing Cursor files and store their resolved path hashes as the baseline.
                    roots,pattern,_=discover()['cursor'];cfg['cursor_baseline']=[hashlib.sha256(str(p.resolve()).encode()).hexdigest() for p in files(roots,pattern)]
        # Handle VS Code Copilot OTLP telemetry settings and optional trusted-workspace hook installation.
        if key=='vscode':
            # Locate the user's VS Code settings.json and display it so they know which file will be updated.
            path=vscode_settings();print('VS Code user settings:',path)
            # Ask before modifying user settings, noting backup and JSONC comment behavior.
            if yes('Back up and configure telemetry in this file? Existing telemetry destination will be replaced; JSONC comments are preserved only in the backup'):
                # Apply OTLP settings and capture the backup/hash record if the file changed.
                r=configure_vscode(path,base)
                # Save the restore record so uninstall can revert VS Code settings cleanly.
                if r:cfg['portable_settings'].append(r)
                # Persist config immediately after modifying external user settings.
                save(cfg)
            # Optionally accept a workspace directory to install executable Copilot hooks into.
            workspace=input('Trusted workspace folder (leave empty for telemetry only): ').strip().strip('"')
            # Proceed with workspace hook installation only if a path was given and the user confirms.
            if workspace and yes('Install executable AI Receipt hooks in this trusted workspace?'):
                # Prompt for the exact Copilot hook operating mode supported by the workspace.
                mode=input('Actual Copilot harness: legacy / transform / observe: ').strip().lower()
                # Validate the chosen mode before touching any files in the workspace.
                if mode not in ('legacy','transform','observe'):raise ValueError('Select a supported harness')
                # Target only our dedicated hook file inside .github/hooks so other hook files remain untouched.
                path=Path(workspace).resolve()/'.github/hooks/ai-receipt.json'
                # Check whether an earlier ai-receipt.json hook file already exists at that path.
                old=path.read_bytes() if path.exists() else None
                # Track any backup file path created so we can roll back on failure and record it for uninstall.
                backup=None
                # If an existing hook file is present, ask before backing it up and replacing it.
                if old is not None:
                    # Skip installing if the user declines to overwrite their existing ai-receipt.json hook.
                    if not yes('Back up and replace the existing AI Receipt hook (other hook files untouched)?'):continue
                    # Move the existing hook file to a timestamped backup before generating the new one.
                    backup=path.with_name(path.name+'.backup-'+str(time.time_ns()));path.rename(backup)
                # Install the new hook configuration, restoring the backup if installation throws an error.
                try:result=install(workspace,mode=='legacy',mode=='transform',explicit_mode=True)
                # Roll back the renamed backup file if install() raised an exception before re-raising.
                except Exception:
                    # Put the backup back only if the target path wasn't created yet.
                    if backup and not path.exists():backup.rename(path)
                    # Propagate the installation error to the caller.
                    raise
                # Record the installed hook file's path, backup, and hash for uninstall, then persist config.
                cfg['portable_settings'].append({'path':str(result),'backup':str(backup) if backup else None,'hash':hashlib.sha256(result.read_bytes()).hexdigest()});save(cfg)
        # Handle Gemini CLI OTLP telemetry configuration and optional protobuf dependency check.
        if key=='gemini':
            # Inform the user that Gemini CLI emits OTLP protobuf traces requiring opentelemetry-proto.
            print('Gemini CLI telemetry adapter uses native trace operation names. Protobuf parsing requires opentelemetry-proto.')
            # Check if opentelemetry-proto is importable in this Python environment.
            try:import opentelemetry.proto.collector.trace.v1.trace_service_pb2
            # If missing, print the exact pip command so the user can install the optional dependency.
            except ImportError:print('Install optional dependency using: '+sys.executable+' -m pip install "opentelemetry-proto>=1.30,<2". Protobuf traces are refused until available.')
            # Ask consent before configuring Gemini CLI's ~/.gemini/settings.json telemetry block.
            if yes('Back up and configure Gemini CLI local telemetry? Detailed traces are enabled locally and filtered before upload; log/metric streams are not collected'):
                # Update Gemini telemetry settings and record the backup/hash if modified.
                r=configure_gemini(Path.home()/'.gemini/settings.json',base)
                # Append the restore record if settings changed.
                if r:cfg['portable_settings'].append(r)
                # Persist config immediately after modifying Gemini settings.
                save(cfg)
        # Optionally configure the prompt-review advice hook for Claude Code or Gemini CLI.
        if key in ('claude','gemini') and yes('Enable optional '+PLATFORMS[key][0]+' prompt review hook? Acceptance can block the original turn and copy a shorter prompt for manual resubmission'):
            # Respect CLAUDE_CONFIG_DIR when set for Claude, or default to ~/.claude / ~/.gemini settings.json.
            path=(Path(os.environ.get('CLAUDE_CONFIG_DIR',str(Path.home()/'.claude'))) if key=='claude' else Path.home()/'.gemini')/'settings.json'
            # Register the prompt-review command hook in the tool's settings.json.
            r=configure_advice(path,key)
            # Record the settings backup/hash if the file was modified.
            if r:cfg['portable_settings'].append(r)
            # Track which platforms have the advice hook enabled and save config.
            cfg['portable_advice'].append(key);save(cfg)
    # Persist the final complete configuration before launching the background helper.
    save(cfg)
    # On Windows, ask whether to register the helper for automatic startup at user sign-in.
    auto=sys.platform=='win32' and yes('Start the lightweight telemetry helper automatically at Windows sign-in?')
    # Launch the background telemetry worker and verify its /health endpoint responds.
    start_helper(cfg,auto)
    # Remind the user to restart their configured AI tools so updated settings/hooks take effect.
    print('Local setup finished. Fully close and reopen configured AI tools. Verify real activity in Receipts.')

# Cleanly disconnect portable setup: stop helper, remove autostart, restore backed-up settings, and log out.
def uninstall():
    # Load the current portable client configuration.
    cfg=load()
    # Ensure portable mode was actually configured before attempting teardown.
    if 'portable_active' not in cfg:raise ValueError('No portable setup')
    # Mark portable_active False and save first so any running portable_worker.py exits its loop cleanly.
    cfg['portable_active']=False;save(cfg)
    # Resolve the Windows Startup script path if applicable.
    p=startup_path()
    # Remove the Windows Startup script if one was created.
    if p:p.unlink(missing_ok=True)
    # Restore every modified settings/hook file in reverse order using its saved backup and SHA-256 hash.
    for rec in reversed(cfg.get('portable_settings',[])):
        # Warn the user to check manually if a file was edited after setup and could not be safely auto-restored.
        if not restore(rec):print('Settings changed since setup; review backup manually:',rec['path'])
    # Notify the AI Receipt server to revoke this device session token.
    try:request('/api/logout',{},cfg,timeout=10)
    # Ignore HTTP 401 (already logged out/revoked), but surface any unexpected HTTP errors.
    except urllib.error.HTTPError as e:
        # Re-raise non-401 HTTP failures so the user knows logout failed unexpectedly.
        if e.code!=401:raise
    # Delete the local config file (retaining caches and backup files) and print completion instructions.
    CONFIG.unlink(missing_ok=True);print('Disconnected. Local caches and backup files retained. Restart configured AI tools.')

# Main CLI entry point handling connect, check, disconnect, and start subcommands.
def main():
    # Parse the positional action (defaulting to 'connect') and optional --ticket path to connection.json.
    ap=argparse.ArgumentParser();ap.add_argument('action',nargs='?',default='connect',choices=['connect','check','disconnect','start']);ap.add_argument('--ticket',default=str(Path(__file__).parent.parent/'connection.json'));args=ap.parse_args()
    # Delegate 'disconnect' to uninstall().
    if args.action=='disconnect':return uninstall()
    # Handle 'check': verify server authentication (/api/me) and local background helper health (/health).
    if args.action=='check':
        # Load saved config, verify the device token against /api/me, print user name, and construct local relay URL.
        cfg=load();me=request('/api/me',config=cfg);print('Authorised:',me.get('name'));base=f"http://127.0.0.1:{cfg['relay_port']}/{cfg['relay_key']}"
        # Probe the local helper's /health endpoint with a 2-second timeout.
        try:
            # Print the relay identifier if the background helper is running and responsive.
            with urllib.request.urlopen(base+'/health',timeout=2) as r:print('Local helper:',json.load(r).get('relay'))
        # Inform the user how to restart the helper if it is currently unreachable.
        except Exception:print('Local helper not reachable; run Start-Helper.')
        # Remind the user to check live activity in Receipts separately; end the 'check' command.
        print('Verify live receipts separately.');return
    # Handle 'start': launch the background helper using the already-saved configuration.
    if args.action=='start':return start_helper(load())
    # Before starting a fresh 'connect', refuse if an active portable or VS Code extension setup already exists.
    if CONFIG.exists():
        # Load existing config to inspect what mode is currently registered.
        old=load()
        # Prevent duplicate portable collectors or overwriting an active portable setup.
        if old.get('portable_active'):raise ValueError('Disconnect previous portable setup before reconnecting; avoids duplicate collection and unsafe account changes.')
        # Prevent mixing portable setup with an older VS Code extension-managed connection.
        if old.get('relay_key'):raise ValueError('Disconnect the old VS Code extension connection first, then disable the extension.')
    # Read the downloaded connection.json ticket and run the browser-approved device enrolment flow.
    p=Path(args.ticket);ticket=json.loads(p.read_text(encoding='utf-8'));rid,url,token=enrol(ticket)
    # Fetch the newly issued device session details from /api/me to verify token validity and session kind.
    me=request('/api/me',config={'url':url,'token':token})
    # Enforce that the exchanged token is specifically a scoped device account rather than a browser session.
    if me.get('session_kind')!='device':raise ValueError('Device account required')
    # Install reviewed runtime into a stable per-user directory, not a temporary Downloads path.
    source=Path(__file__).parent.resolve()
    # Copy the integration runtime files (excluding __pycache__ and .pyc) to RUNTIME if running from another folder.
    if source!=RUNTIME.resolve():shutil.copytree(source,RUNTIME,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    # Save the initial paired config so the next configuration step can load it from disk.
    cfg={'url':url,'token':token,'user':me,'portable_active':True,'portable_settings':[]};save(cfg)
    p.unlink(missing_ok=True) # consumed ticket; the downloaded archive may still exist but cannot be reused
    # Run configuration from stable runtime so hook paths remain valid after deleting the extracted ZIP.
    if source!=RUNTIME.resolve():
        # Re-invoke portable_setup.py from RUNTIME in internal `_configure` mode passing the request ID.
        subprocess.run([sys.executable,str(RUNTIME/'portable_setup.py'),'_configure',rid],check=True)
    # If already running directly from RUNTIME, run interactive configuration in-process.
    else:configure(cfg)

# Script entry point supporting both normal CLI invocation and the internal `_configure` stage.
if __name__=='__main__':
    # Wrap execution so expected errors and Ctrl+C print a concise message without leaking tracebacks or tokens.
    try:
        # Internal stage invoked after copying files to RUNTIME: configure tools, then acknowledge completion to the server.
        if len(sys.argv)==3 and sys.argv[1]=='_configure':
            # Run interactive tool configuration using the saved device config.
            configure(load())
            # Notify the backend pairing flow that local configuration finished (best-effort; link may have expired).
            try:request('/api/connect/'+sys.argv[2]+'/configured',{},load(),timeout=8)
            # Do not fail setup if only the optional acknowledgement call expired or failed.
            except Exception:print('Device authorised; setup acknowledgement expired. Check actual receipts.')
        # Normal user-facing CLI invocation.
        else:main()
    # Catch exceptions and KeyboardInterrupt, print only the safe message/type to stderr, and exit with status 1.
    except (Exception,KeyboardInterrupt) as e:
        # Display ValueError messages directly (they are user-facing), or only the exception class name otherwise.
        print('Setup stopped:',str(e) if isinstance(e,ValueError) else type(e).__name__,file=sys.stderr);sys.exit(1)

# ==============================================================================
# File: integration/setup.py
# What this file does in our project:
#   Provides the main CLI setup and configuration tool (`pair`,
#   `install-copilot`, `launch`, `preferences`, `cache-answer`, and `revoke`)
#   for connecting a developer's machine to the AI Receipt server.
# What it is responsible for:
#   1. Pairing a device via a one-time dashboard code and persisting initial
#      privacy, caching, indexing, and consent preferences locally.
#   2. Installing Copilot workspace hooks and launching editor/CLI tools with
#      OpenTelemetry (OTLP) environment variables pointing to AI Receipt.
#   3. Updating user preferences, manually storing encrypted local cache
#      entries, and revoking/cleaning up device credentials on logout.
# ==============================================================================

"""One-time browser pairing and integration configuration; no resident GUI."""
# Standard-library imports: argparse for subcommands, getpass for hidden code/prompt entry,
# os/subprocess/sys for launching tools with custom env vars, socket for default hostname,
# urllib.parse and json for URL/data handling support.
import argparse, getpass, os, socket, subprocess, sys, urllib.parse, json
# Import client config load/save helpers, HTTP request wrapper, URL validator, and config file Path.
from client import load, save, request, validate_url, CONFIG
# Import the Copilot workspace hook installer helper.
from install_hooks import install

# Main CLI entry point dispatching subcommands for pairing, hooks, launching, preferences, caching, and revocation.
def main():
    # Create the top-level parser and require one of the integration subcommands under `action`.
    p=argparse.ArgumentParser(); sub=p.add_subparsers(dest='action',required=True)
    # Define the `pair` subcommand with server URL, device label (defaulting to hostname), and routing consent flag.
    pair=sub.add_parser('pair');pair.add_argument('--server',required=True);pair.add_argument('--label',default=socket.gethostname());pair.add_argument('--allow-routing-text',action='store_true',help='Opt in to transient cloud classification of non-sensitive standalone prompt text')
    # Add boolean flags on `pair` for local private answer caching, team answer sharing, and local repo indexing.
    pair.add_argument(
    '--allow-local-cache',
    action=argparse.BooleanOptionalAction,
    default=True,
    help='Automatically cache eligible answers privately'
);pair.add_argument('--allow-team-answer-sharing',action='store_true',help='Authorise eligible standalone answers to be shared automatically with your authorised team for seven days');pair.add_argument(
            '--allow-repo-index',
            action=argparse.BooleanOptionalAction,
            default=True,
            help='Enable local repository indexing'
        )
    # Define the `install-copilot` subcommand accepting a workspace path plus optional --legacy or --transform modes.
    hook=sub.add_parser('install-copilot');hook.add_argument('workspace');hook.add_argument('--legacy',action='store_true');hook.add_argument('--transform',action='store_true')
    # Define the `launch` subcommand capturing all remaining command tokens to execute with OTLP telemetry env vars.
    launch=sub.add_parser('launch');launch.add_argument('command',nargs=argparse.REMAINDER)
    # Define the `preferences` subcommand and its initial set of consent, model, and available-model flags.
    pref=sub.add_parser('preferences');pref.add_argument('--allow-routing-text',choices=['yes','no']);pref.add_argument('--model');pref.add_argument('--available-model',action='append')
    # Add remaining `preferences` flags for repo indexing, caching, team answer sharing, and semantic matching.
    pref.add_argument('--repo-index',choices=['yes','no']);pref.add_argument('--auto-cache',choices=['yes','no'],help='Opt in to local automatic caching of eligible standalone Copilot answers');pref.add_argument('--cache',choices=['yes','no']);pref.add_argument('--team-answer-sharing',choices=['yes','no'],help='Account-level approval of automatic team answer publication');pref.add_argument('--semantic',choices=['yes','no'])
    # Register `cache-answer` (manual encrypted local cache entry) and `revoke` (device logout/cleanup) subcommands.
    sub.add_parser('cache-answer');sub.add_parser('revoke')
    # Parse CLI arguments into namespace `a`.
    a=p.parse_args()
    # Subcommand: pair this workstation with the AI Receipt server using a one-time browser code.
    if a.action=='pair':
        # Validate the server URL and prompt securely for the one-time pairing code from the dashboard.
        url=validate_url(a.server);code=getpass.getpass('Paste one-time code from dashboard Devices: ')
        # Exchange the one-time code and device label for a device token and user profile via `/api/devices/pair`.
        data=request('/api/devices/pair',{'code':code,'label':a.label}, {'url':url},timeout=15)
        # Save token, user metadata, and initial consent/cache/index policy flags locally, then confirm pairing.
        save({'url':url,'token':data['token'],'user':data['user'],'routing_consent':a.allow_routing_text,'cache_policy_v2':a.allow_local_cache or a.allow_team_answer_sharing,'cache_enabled':a.allow_local_cache or a.allow_team_answer_sharing,'auto_cache':a.allow_local_cache or a.allow_team_answer_sharing,'matching_consent':a.allow_team_answer_sharing,'auto_share_answers':a.allow_team_answer_sharing,'answer_policy_v3': True,'repo_index': a.allow_repo_index,'semantic': True});print('Paired as',data['user']['email'])
    # Subcommand: install AI Receipt hook configuration into a developer workspace and persist mode flags.
    elif a.action == 'install-copilot':
        # Import Path locally for resolving the target workspace directory.
        from pathlib import Path

        # Load the existing device config so we can record the chosen hook mode alongside it.
        cfg = load()
        # Resolve the workspace argument to an absolute canonical path.
        workspace = Path(a.workspace).resolve()

        # Install the workspace hook file with explicit mode flags and replacement enabled.
        path = install(
            workspace,
            legacy=a.legacy,
            transform=a.transform,
            explicit_mode=True,
            replace=True
        )

        # Persist the selected legacy/transform mode booleans into local config.
        cfg.update(
            legacy=a.legacy,
            transform=a.transform
        )

        # Write the updated configuration back to disk.
        save(cfg)

        # Print confirmation details showing the target workspace and generated hook config path.
        print('Hooks installed successfully')
        print('Workspace:', workspace)
        print('Configuration:', path)
    # Subcommand: launch a child command (such as VS Code) with OpenTelemetry env vars configured for AI Receipt.
    elif a.action=='launch':
        # Load the saved device token/server URL and extract the target command list.
        cfg=load();cmd=a.command
        # Strip a leading `--` separator if the caller used one to delimit target command flags.
        if cmd and cmd[0]=='--':cmd=cmd[1:]
        # Fail with a CLI usage error if no target command was supplied.
        if not cmd:p.error('Specify a command')
        # Clone the current process environment so we only inject OTLP vars into the child process.
        env = os.environ.copy()

        # Build the Bearer authorization header string required by our OTLP ingestion endpoints.
        headers = "Authorization=Bearer " + cfg["token"]

        # Configure Copilot and standard OpenTelemetry exporters to send trace telemetry (without prompt content).
        env.update(
            COPILOT_OTEL_ENABLED="true",
            COPILOT_OTEL_ENDPOINT=cfg["url"],
            COPILOT_OTEL_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_ENDPOINT=cfg["url"],
            OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=cfg["url"] + "/v1/traces",
            OTEL_EXPORTER_OTLP_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_TRACES_PROTOCOL="http/json",
            OTEL_EXPORTER_OTLP_HEADERS=headers,
            OTEL_EXPORTER_OTLP_TRACES_HEADERS=headers,
            OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT="false",
            COPILOT_OTEL_CAPTURE_CONTENT="false"
        )
        # On Windows, launching `code` directly resolves to `code.cmd`, so prefer `Code.exe` to avoid cmd.exe shell parsing.
        if sys.platform=='win32' and cmd[0]=='code':
            # code.cmd is a trusted installed launcher; use Code.exe if cmd is unavailable.
            import shutil
            # Locate the `code` executable or batch launcher on PATH.
            path=shutil.which('code')
            # Abort with a helpful message if VS Code is not discoverable on PATH.
            if not path:p.error('VS Code launcher not on PATH; specify Code.exe')
            # Avoid shell interpretation of arguments supplied by the caller.
            if path.lower().endswith('.cmd'):
                # Import Path locally to navigate from `<VSCode>/bin/code.cmd` up to `<VSCode>/Code.exe`.
                from pathlib import Path
                # Compute the expected sibling `Code.exe` path two levels above `bin/code.cmd`.
                exe=Path(path).resolve().parent.parent/'Code.exe'
                # Swap `cmd[0]` to `Code.exe` when present so subprocess executes the binary directly.
                if exe.exists():cmd[0]=str(exe)
        # Execute the wrapped command without a shell and propagate its exit code cleanly.
        raise SystemExit(subprocess.call(cmd,env=env))
    # Subcommand: update persisted consent, model, caching, indexing, and semantic preferences locally.
    elif a.action=='preferences':
        # Load the existing device configuration dictionary.
        cfg=load()
        # Update transient routing text consent if explicitly specified.
        if a.allow_routing_text is not None:cfg['routing_consent']=a.allow_routing_text=='yes'
        # Update the user's preferred/selected model ID if provided.
        if a.model is not None:cfg['selected_model']=a.model
        # Update the list of available model IDs if provided via --available-model.
        if a.available_model is not None:cfg['available_model_ids']=a.available_model
        # Update both v2 policy flag and cache_enabled when --cache is toggled.
        if a.cache is not None:cfg['cache_policy_v2']=cfg['cache_enabled']=a.cache=='yes'
        # Update automatic local caching preference when --auto-cache is provided.
        if a.auto_cache is not None:cfg['auto_cache']=a.auto_cache=='yes'
        # Update team answer sharing; enabling it also turns on local caching and matching consent prerequisites.
        if a.team_answer_sharing is not None:
            # Store the boolean auto_share_answers preference.
            cfg['auto_share_answers']=a.team_answer_sharing=='yes'
            # Enabling team answer sharing automatically enables required cache and matching consent flags.
            if cfg['auto_share_answers']:cfg['cache_policy_v2']=cfg['cache_enabled']=cfg['auto_cache']=cfg['matching_consent']=True
        # Update local repository indexing preference if provided.
        if a.repo_index is not None:cfg['repo_index']=a.repo_index=='yes'
        # Update semantic cache fallback preference if provided.
        if a.semantic is not None:cfg['semantic']=a.semantic=='yes'
        # User preference is not proof of actual model or full context; native hooks remain conservative.
        # Persist the updated configuration dictionary and inform the user.
        save(cfg);print('Preferences saved')
    # Subcommand: interactively store an encrypted prompt/model/answer entry in the local cache.
    elif a.action=='cache-answer':
        # Import local encrypted cache storage helper lazily.
        from local_cache import remember
        # Load current device configuration to verify cache enablement and get user ID.
        cfg=load()
        # Require local caching to be enabled before writing an entry.
        if not cfg.get('cache_enabled'):p.error('Enable explicit approved local cache first')
        # Prompt for the standalone prompt (hidden), actual model ID, and approved answer (hidden).
        prompt=getpass.getpass('Stable standalone prompt: ');model=input('Actual model ID: ');answer=getpass.getpass('Approved answer: ')
        # Encrypt and store the entry locally with expiry; fail if secure local cache storage is unavailable.
        if not remember(prompt,model,answer,cfg['user']['id'],cfg.get('semantic',False)):p.error('Secure local cache is unavailable')
        # Confirm to the user that the answer was encrypted and saved locally.
        print('Stored encrypted locally with expiry')
    # Subcommand: log out the paired device on the server and delete the local config file.
    elif a.action=='revoke':
        # Notify `/api/logout` to invalidate the token, remove the local CONFIG file if present, and confirm revocation.
        request('/api/logout',{},load());CONFIG.unlink(missing_ok=True);print('Device revoked')
# Standard Python script guard so main() executes only when run directly as a CLI tool.
if __name__=='__main__':main()

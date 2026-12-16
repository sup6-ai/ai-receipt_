# ==============================================================================
# File: integration/extension_bridge.py
# Role in project: Local CLI/JSON-over-stdin bridge invoked by the VS Code
#                  extension on Windows/desktop to manage device pairing safely.
# Responsibilities:
#   1. Expose safe `info(cfg)` projection and ephemeral loopback port reservation
#      (`reserve_port`) without ever passing tokens on the command line.
#   2. Handle extension bridge actions (`status`, `save`, `forget_revoked`,
#      `check`, `configured`, `preferences`, `install`, `disconnect`) while
#      respecting configurations owned by the standalone AI Receipt Setup app.
#   3. Enforce race-condition guards (`expected_relay_key`, token checks) and
#      safe hook backup/restore during workspace hook replacement.
#   4. Emit structured JSON responses to stdout and sanitize error outputs so
#      tokens or raw payloads are never leaked.
# ==============================================================================
"""Local Windows extension bridge. Credentials travel over stdin and DPAPI, not CLI args."""
# Import standard JSON, stdin/stdout/argv/exit, cryptographic token, socket, HTTP error, and OS modules.
import json, sys, secrets, socket, urllib.error, os
# Import `Path` for resolving workspace directory and `.github/hooks/ai-receipt.json` paths.
from pathlib import Path
# Import local config persistence, authenticated `request`, origin validator, and `CONFIG` path.
from client import load, save, request, validate_url, CONFIG
# Import workspace Copilot hook installer used by the `install` action.
from install_hooks import install


# Build a sanitized status dictionary for the VS Code extension, omitting raw device tokens.
def info(cfg):
    # Return the origin, user profile, local relay coordinates, and normalized boolean feature/consent flags.
    return {'url':cfg['url'],'user':cfg['user'],'relay_port':cfg.get('relay_port'),
            'relay_key':cfg.get('relay_key'),'cache':bool(cfg.get('private_reuse_enabled',True)),
            'repo':bool(cfg.get('repo_index')),'routing':bool(cfg.get('routing_consent')), 'matching':bool(cfg.get('matching_consent')), 'compression':bool(cfg.get('compression_consent')), 'autoShare':bool(cfg.get('auto_share_answers')), 'answerPolicyReviewed':bool(cfg.get('answer_policy_v3'))}


# Ask the OS to bind an ephemeral TCP port on loopback (`127.0.0.1:0`) and return the assigned port number.
def reserve_port():
    # Open a temporary socket bound to port 0 so the OS picks a free port, then close and return that port number.
    with socket.socket() as s:
        # Bind to localhost port 0 and immediately read back the OS-allocated port via `getsockname()[1]`.
        s.bind(('127.0.0.1',0));return s.getsockname()[1]


# Dispatch a single extension bridge command (`action`) with its parsed JSON stdin payload (`data`).
def main(action,data):
    # Handle `status`: report current extension-managed config, or `None` if unpaired or managed by Setup app.
    if action=='status':
        # Return `None` immediately when no `device.json` file exists yet.
        if not CONFIG.exists(): return None
        # Load and unseal the current local device configuration.
        current=load()
        # Hide/yield control if this machine is currently managed by the standalone desktop Setup app.
        if current.get("desktop_authorized") or current.get("portable_settings"):return None
        # Return the sanitized extension status summary.
        return info(current)
    # Handle `save`: validate a newly paired device token, revoke any superseded token, and store config.
    if action=='save':
        # Validate the server origin URL and extract the paired bearer token from stdin JSON.
        url=validate_url(data['url']); token=data['token']
        # Confirm with `/api/me` that the token is active before persisting it locally.
        me=request('/api/me',config={'url':url,'token':token},timeout=10)
        # Ensure the token belongs to a `'device'` session rather than a browser/cookie session.
        if me.get('session_kind')!='device':raise ValueError('Device authorisation required')
        # Read any existing local config so we can preserve matching-account preferences and revoke old tokens.
        old=load() if CONFIG.exists() else {}
        # Refuse to overwrite a device configuration actively owned by AI Receipt Setup.
        if old.get("desktop_authorized") or old.get("portable_settings"):
            # Instruct the user to disconnect via the Setup app before pairing through the VS Code extension.
            raise ValueError("Disconnect through AI Receipt Setup first")
        # If replacing a different previous token, best-effort revoke the old token on the backend.
        if old.get("token") and old["token"]!=token:
            # Call `/api/logout` with the old config, tolerating 401 if that old token was already revoked.
            try: request("/api/logout",{},old,timeout=8)
            # Re-raise unexpected HTTP errors while ignoring 401 Unauthorized.
            except urllib.error.HTTPError as exc:
                # Only non-401 HTTP errors should abort replacing the stale token.
                if exc.code!=401:raise
        # Construct the fresh device config with a newly reserved relay port/key and safe default False consent flags.
        cfg={'url':url,'token':token,'user':me,'relay_port':reserve_port(),'relay_key':secrets.token_urlsafe(32),
             'private_reuse_enabled':True,'cache_enabled':False,'auto_cache':False,'repo_index':False,'routing_consent':False,'semantic':False,'cache_policy_v2':False,'matching_consent':False,'compression_consent':False,'auto_share_answers':False,'answer_policy_v3':False}
        # Keep previously approved preferences only if same account and origin.
        # Carry forward prior opt-in preferences only when re-pairing the exact same user ID on the exact same server URL.
        if old.get('url')==url and old.get('user',{}).get('id')==me['id']:
            # Copy each persisted boolean preference flag from the previous config.
            for key in ('cache_enabled','auto_cache','repo_index','routing_consent','semantic','cache_policy_v2','matching_consent','compression_consent','auto_share_answers','answer_policy_v3'):
                # Coerce each restored preference to a strict Python `bool`.
                cfg[key]=bool(old.get(key))
            # Preserve `private_reuse_enabled` (defaulting to True if absent in older config files).
            cfg['private_reuse_enabled']=bool(old.get('private_reuse_enabled',True))
        # Atomically write the new config (DPAPI-sealed on Windows) and return its sanitized summary.
        save(cfg);return info(cfg)
    # All remaining actions require an existing configuration loaded from `device.json`.
    cfg=load()
    # Prevent the VS Code extension from mutating or disconnecting a device managed by AI Receipt Setup.
    if cfg.get("desktop_authorized") or cfg.get("portable_settings"):
        # Fail clearly so the user uses the Setup app to manage or disconnect this device.
        raise ValueError("This device is managed by AI Receipt Setup")
    # Handle `forget_revoked`: verify the token is genuinely revoked (401) on the server before deleting `device.json`.
    if action=="forget_revoked":
        # Ignore stale requests whose `key` does not match the current config's `relay_key`.
        if cfg.get("relay_key")!=data.get("key"):return False
        # Probe `/api/me` to confirm whether the server actually rejects the stored token with HTTP 401.
        try:request("/api/me",config=cfg,timeout=8)
        # Inspect HTTP errors from `/api/me` to detect true token revocation.
        except urllib.error.HTTPError as exc:
            # Remove `device.json` only on HTTP 401 and only if the on-disk token still matches `cfg`.
            if exc.code==401 and load().get("token")==cfg.get("token"):
                # Delete `device.json` cleanly and report True so the extension clears its paired state.
                CONFIG.unlink(missing_ok=True)
                # Confirm to the caller that the revoked config was removed.
                return True
            # Propagate non-401 HTTP errors (or mismatched concurrent edits).
            raise
        # If `/api/me` succeeded, the token is still valid, so do not delete `device.json`.
        return False
    # Handle `check`: verify the paired token against `/api/me` and return the current `info(cfg)` snapshot.
    if action=='check':
        # Ping `/api/me` to ensure the token has not been revoked before returning status info.
        request('/api/me',config=cfg,timeout=8);return info(cfg)
    # Handle `configured`: notify the backend connect-session endpoint that the extension finished local setup.
    if action=='configured':
        # Mark the specified pairing flow ID as configured on the server and acknowledge `{ok: True}`.
        request('/api/connect/'+data['id']+'/configured',{},cfg,timeout=8);return {'ok':True}
    # Handle `preferences`: validate relay key & active session, then update consent/caching flags atomically.
    if action=='preferences':
        # Guard against applying preferences from a stale UI modal after the user switched accounts.
        if data.get('expected_relay_key') != cfg.get('relay_key'):
            # Abort so one account's preference dialog never modifies another account's config.
            raise ValueError('Account changed while preferences were open')
        # Verify the token is still valid on the server before saving updated preferences.
        request('/api/me',config=cfg,timeout=8)
        # If the user dismissed/cancelled the v3 policy modal, record only `answer_policy_v3 = True` without changing toggles.
        if data.get('cancelled') is True:
            # Mark that the v3 answer policy prompt has been reviewed/dismissed.
            cfg['answer_policy_v3']=True
            # Re-check the on-disk token right before writing in case another process re-paired concurrently.
            if load().get('token') != cfg.get('token'):raise ValueError('Account changed while preferences were open')
            # Save the updated flag and return the refreshed info dict.
            save(cfg);return info(cfg)
        # Map each incoming camelCase/short UI preference field onto its corresponding `device.json` config key.
        for key,source in [('cache_enabled','cache'),('auto_cache','cache'),('repo_index','repo'),('routing_consent','routing'),('cache_policy_v2','cache'),('matching_consent','matching'),('compression_consent','compression'),('auto_share_answers','autoShare')]:
            # Update the config flag strictly to a boolean when that field is present in `data`.
            if source in data:cfg[key]=data[source] is True
        # Keep legacy `private_reuse_enabled` synchronized with the `cache` toggle when supplied.
        if 'cache' in data: cfg['private_reuse_enabled']=data['cache'] is True
        # Enforce the invariant that auto-sharing answers requires both local caching and matching consent.
        cfg['auto_share_answers']=bool(cfg.get('auto_share_answers') and cfg.get('cache_enabled') and cfg.get('matching_consent'))
        # Record that the v3 answer policy has been reviewed.
        cfg['answer_policy_v3']=True
        # Re-check the on-disk token immediately before saving to avoid overwriting a concurrent re-pair.
        if load().get('token') != cfg.get('token'):raise ValueError('Account changed while preferences were open')
        # Persist the updated preferences and return the sanitized info summary.
        save(cfg);return info(cfg)
    # Handle `install`: install (or atomically back up and replace) `.github/hooks/ai-receipt.json` in a workspace.
    if action=='install':
        # Read the requested harness mode and resolve the target workspace directory path.
        mode=data['mode'];root=Path(data['workspace']).resolve()
        # Reject any harness mode other than the three supported modes (`legacy`, `transform`, `observe`).
        if mode not in ('legacy','transform','observe'):raise ValueError('Choose a supported harness')
        # Compute the workspace Copilot hook file path.
        path=root/'.github'/'hooks'/'ai-receipt.json'
        # If the hook already exists and the user explicitly opted to replace it, back it up first.
        if path.exists() and data.get('replace') is True:
            # The user explicitly approved backing up and replacing this one file.
            # Choose a random-suffixed backup filename in the same `.github/hooks` folder.
            backup=path.with_name('ai-receipt.json.backup-'+secrets.token_hex(6))
            # Rename the existing hook file to the backup path before writing the replacement.
            path.rename(backup)
            # Install the new hook file and restore the backup if installation throws an error.
            try: result=install(root,mode=='legacy',mode=='transform',explicit_mode=True)
            # Recover the original hook file on any installation exception before re-raising.
            except Exception:
                # Move the backup back into place only if no partial new hook file was written.
                if not path.exists():backup.rename(path)
                # Re-raise the installation failure so the bridge reports the error to the extension.
                raise
            # Return both the installed hook path and the created backup file path.
            return {'path':str(result),'backup':str(backup)}
        # Otherwise run `install()` directly (which raises if an existing hook would be overwritten without `replace`).
        return {'path':str(install(root,mode=='legacy',mode=='transform',explicit_mode=True))}
    # Handle `disconnect`: revoke the device token on the server (tolerating 401) and delete `device.json`.
    if action=='disconnect':
        # Call `/api/logout` on the backend to revoke the active device token.
        try: request('/api/logout',{},cfg,timeout=10)
        # Ignore HTTP 401 (already revoked) while re-raising other HTTP errors so network/server errors surface.
        except urllib.error.HTTPError as e:
            # Propagate HTTP errors other than 401 Unauthorized.
            if e.code!=401:raise
        # Delete the local `device.json` file and return `{ok: True}`.
        CONFIG.unlink(missing_ok=True);return {'ok':True}
    # Reject any unrecognized action name explicitly.
    raise ValueError('Unknown action')

# CLI entrypoint: read action from `sys.argv[1]` and JSON input from `sys.stdin`, then write JSON result/error to stdout.
if __name__=='__main__':
    # Run the requested bridge action and wrap its return value in `{'result': ...}` JSON on stdout.
    try:
        # Parse stdin JSON, invoke `main(action, data)`, and print the serialized JSON response.
        print(json.dumps({'result':main(sys.argv[1],json.load(sys.stdin))}))
    # Report backend HTTP failures with status code only (no raw server body) and exit with code 1.
    except urllib.error.HTTPError as e:
        # Print structured HTTP error JSON for the VS Code extension and exit non-zero.
        print(json.dumps({'error':f'Server returned HTTP {e.code}','status':e.code}));sys.exit(1)
    # Catch all other failures, printing safe `ValueError` messages or exception type names only.
    except Exception as e:
        # Avoid printing secrets or raw payloads in errors.
        # Print sanitized error JSON (message only for explicit `ValueError`, class name otherwise) and exit non-zero.
        print(json.dumps({'error':str(e) if isinstance(e,ValueError) else type(e).__name__}));sys.exit(1)

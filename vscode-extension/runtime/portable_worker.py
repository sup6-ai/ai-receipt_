# ==============================================================================
# File: integration/portable_worker.py
# Purpose in our project:
#   Runs the opt-in background telemetry helper for the portable (non-extension)
#   AI Receipt setup on the developer's machine.
# Responsibilities:
#   - Host the local OTLP HTTP telemetry relay (`Server`) with sanitization
#     enabled so VS Code and Gemini CLI can export spans locally.
#   - Periodically scan enabled local agent logs (`copilot`, `claude`, `codex`,
#     `cursor`) for records created at or after `portable_since` and upload them
#     in batched OTLP `resourceSpans` payloads to `/v1/traces`.
#   - Watch for local deactivation, token/key changes, or server-side device
#     revocation and tear down cleanly when disconnected.
# ==============================================================================
"""Opt-in per-user background helper; no model request proxy or graphical companion."""
# Standard library modules for stderr/exit, polling sleep, daemon threading, and SHA-256 baseline matching.
import sys,time,threading,hashlib
# Project client helpers for reading saved device config and posting authenticated telemetry batches.
from client import load,request
# Local agent log discovery, file enumeration, trace parsing, and OTLP attribute formatting helpers.
from local_agents import discover,files,parse,attr
# Local OTLP HTTP relay server that receives, sanitizes, and forwards traces from configured tools.
from telemetry_relay import Server

# Filter parsed trace span dicts so only events starting at or after the setup cutoff timestamp are uploaded.
def eligible_rows(agent,rows,cutoff):
    # Convert cutoff seconds to nanoseconds and keep spans whose startTimeUnixNano meets or exceeds it.
    return [s for s in rows if int(s['startTimeUnixNano'])>=int(cutoff*1e9)]

# Scan enabled local log readers for new or updated files and forward eligible spans to the backend.
def collect(cfg,state):
    # Resolve the discovery registry mapping each agent name to (roots, pattern, executable).
    registry=discover()
    # Iterate only over log-based readers explicitly consented to during portable_setup.
    for agent in cfg.get('portable_readers',[]):
        # Ignore unknown or non-log-reader keys defensively.
        if agent not in ('copilot','claude','codex','cursor'):continue
        # Look up the root folders and glob pattern for this agent's local log files.
        roots,pattern,_=registry[agent]
        # Walk every matching log file found under the agent's root directories.
        for path in files(roots,pattern):
            # Guard each file individually so one unreadable or partially-written file never stalls other files.
            try:
                # For Cursor, skip files whose resolved path hash was already present in the pre-setup baseline.
                if agent=='cursor' and hashlib.sha256(str(path.resolve()).encode()).hexdigest() in cfg.get('cursor_baseline',[]):continue
                # Read file size and nanosecond mtime to build a fast change-detection signature.
                st=path.stat();sig=(st.st_size,st.st_mtime_ns)
                # Skip files already processed at this exact size/mtime or not modified since setup began.
                if state.get(path)==sig or st.st_mtime<cfg['portable_since']:continue
                # Parse agent-specific log entries into spans and filter out rows older than portable_since.
                rows=eligible_rows(agent,parse(agent,path),cfg['portable_since'])
                # Stable span IDs allow retries; don't combine native and log readers for same surface.
                # Upload spans in chunks of up to 200 to keep HTTP request payloads bounded.
                for i in range(0,len(rows),200):
                    # Wrap the span slice in an OTLP resourceSpans payload tagged with `<agent>-local-log`.
                    body={'resourceSpans':[{'resource':{'attributes':[attr('service.name',agent+'-local-log')]},'scopeSpans':[{'spans':rows[i:i+200]}]}]}
                    # Post the trace batch to the AI Receipt backend with a 12-second timeout.
                    request('/v1/traces',body,cfg,timeout=12)
                # Record the file signature only after all batches uploaded successfully so failures retry next cycle.
                state[path]=sig
            # Ignore transient I/O, parse, or network errors and retry on the next 10-second polling pass.
            except Exception:
                # Files may be incomplete or server unavailable; retry next scan without logging content.
                continue

# Main background worker loop hosting the local OTLP relay and polling local logs every 10 seconds.
def run():
    # Load the persisted portable configuration from disk.
    cfg=load()
    # Exit immediately if portable mode is disabled or not yet active.
    if not cfg.get('portable_active'):return
    # Capture the initial relay key and start the local sanitizing OTLP relay server on the configured port.
    key=cfg['relay_key']; server=Server(cfg['relay_port'],key,sanitize=True)
    # Run the HTTP relay in a background daemon thread and initialize the per-file scan cache (`state`).
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();state={}
    # Keep polling until deactivated, re-paired, or revoked, guaranteeing server shutdown in `finally`.
    try:
        # Poll config state and local agent logs continuously every 10 seconds.
        while True:
            # Reload config from disk on every tick so uninstall() or re-setup takes effect promptly.
            now=load()
            # Stop the worker if portable mode was disabled or the relay key / device token changed.
            if not now.get('portable_active') or now.get('relay_key')!=key or now.get('token')!=cfg['token']:break
            # Import revocation/disconnect helpers lazily to keep startup lightweight.
            from desktop_config import revoked,disconnect
            # If the server revoked this device token remotely, perform local cleanup and exit.
            if revoked(now):
                # A running setup window holds this lock and handles its own cleanup.
                from desktop_setup import setup_lock
                # Acquire the setup lock if available before disconnecting so we never race with an active setup UI.
                try:
                    # Run full local disconnect cleanup under the mutual-exclusion setup lock.
                    with setup_lock():disconnect(now)
                # If setup_lock raises ValueError (already locked by an active setup window), let that window clean up.
                except ValueError:pass
                # Exit the worker loop after handling revocation.
                break
            # Scan local agent logs for newly eligible spans and wait 10 seconds before the next pass.
            collect(now,state);time.sleep(10)
    # Always shut down the HTTP relay thread and close the listening socket when exiting the loop.
    finally:server.shutdown();server.server_close()
# Script entry point when launched detached by portable_setup.py or Windows Startup.
if __name__=='__main__':
    # Run the worker loop and report only the exception class name on fatal errors to avoid leaking secrets.
    try:run()
    # Print a terse error label to stderr and exit non-zero so process managers see the failure cleanly.
    except Exception as e:print('AI Receipt helper stopped: '+type(e).__name__,file=sys.stderr);sys.exit(1)

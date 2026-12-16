# ==============================================================================
# File: integration/probe_copilot_capture.py
# Purpose in our project:
#   A temporary schema-only diagnostic probe to inspect what fields and
#   transcript structure VS Code Copilot exposes across `userPromptSubmitted`
#   and `agentStop` hook events—without ever recording prompt or response text.
# Responsibilities:
#   - Install a probe hook config (`.github/hooks/ai-receipt-capture-probe.json`)
#     hooking both `userPromptSubmitted` (`submit`) and `agentStop` (`stop`).
#   - Correlate a single harmless test prompt's session via a SHA-256 session
#     hash marker (`capture-probe-session.json`).
#   - Validate any reported `transcriptPath` against strict allowlisted Copilot
#     / VS Code directories, extension, and size bounds, then summarize only
#     event type names, key names, and content value types to `capture-probe-result.jsonl`.
# ==============================================================================
"""Temporary Copilot response-capture probe. Logs schema only, not content."""
# Standard library CLI argument parser for `install` and `run` subcommands.
import argparse
# Standard library SHA-256 hashing so session IDs are correlated without logging raw IDs.
import hashlib
# Standard library JSON parsing/serialization for hook payloads, transcripts, and schema logs.
import json
# Standard library os module for reading COPILOT_HOME and APPDATA environment variables.
import os
# Standard library regex module for strict allowlisting of key/event identifier names.
import re
# Standard library shlex module for POSIX shell-quoting the bash hook command.
import shlex
# Standard library sys module for reading stdin, writing stderr, and locating the Python executable.
import sys
# Path for safe path resolution, suffix/file checks, and parent directory checks.
from pathlib import Path

# Exact harmless test prompt required before this probe records session correlation or transcript schema.
PROMPT = 'AI Receipt response capture test: define Python in one sentence.'
# Output JSONL file next to this script where schema-only diagnostic events are appended.
LOG = Path(__file__).resolve().with_name('capture-probe-result.jsonl')
# Temporary session-correlation file storing only the SHA-256 hash of the test prompt's session ID.
MARK = Path(__file__).resolve().with_name('capture-probe-session.json')


# Append a single ASCII-safe JSON line to the schema-only probe log file.
def emit(data):
    # Open the log file in append mode and write one compact JSON record per line.
    with LOG.open('a', encoding='utf-8') as f:
        # Serialize with ensure_ascii=True so log output remains strictly ASCII.
        f.write(json.dumps(data, ensure_ascii=True) + '\n')


# Extract sorted, identifier-safe dictionary key names (never values) for schema inspection.
def keys(value):
    # Return matching key names if `value` is a dict, otherwise return an empty list.
    return sorted(k for k in value if isinstance(k, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,79}', k)) if isinstance(value, dict) else []


# Validate that a reported transcript path is a real <=4 MB `.jsonl` file inside known Copilot/VS Code roots.
def allowed_path(value):
    # Reject non-string transcript paths immediately.
    if not isinstance(value, str):
        # Return None to indicate no supported transcript path is available.
        return None
    # Resolve symlinks/relative segments and enforce directory, extension, and size limits safely.
    try:
        # Strictly resolve the path (must already exist on disk).
        p = Path(value).resolve(strict=True)
        # Start the allowlist with Copilot CLI's default session-state directory.
        roots = [Path.home()/'.copilot'/'session-state']
        # Include custom COPILOT_HOME session-state directory if configured in the environment.
        if os.environ.get('COPILOT_HOME'):
            # Append the overridden Copilot home session-state root.
            roots.append(Path(os.environ['COPILOT_HOME'])/'session-state')
        # On Windows, include VS Code and VS Code Insiders User directories under %APPDATA%.
        if os.environ.get('APPDATA'):
            # Extend allowlisted roots with both stable and Insiders VS Code User folders.
            roots += [Path(os.environ['APPDATA'])/name/'User' for name in ('Code', 'Code - Insiders')]
        # Reject any file outside all allowlisted Copilot/VS Code root directories (prevents arbitrary file reads).
        if not any(p.is_relative_to(root.resolve()) for root in roots):
            # Signal disallowed path location.
            return None
        # Require a regular `.jsonl` file at most 4,000,000 bytes in size.
        if p.suffix != '.jsonl' or not p.is_file() or p.stat().st_size > 4_000_000:
            # Signal unsupported file type or oversized transcript.
            return None
        # Return the validated, resolved transcript Path.
        return p
    # Treat missing files, permission errors, or invalid paths as unavailable without crashing the hook.
    except (OSError, ValueError):
        # Return None so the caller logs `no_supported_transcript_path`.
        return None


# Process a `submit` (`userPromptSubmitted`) or `stop` (`agentStop`) hook payload and log schema metadata.
def run(event, payload):
    # Read session identifier using either camelCase or snake_case field names.
    sid = payload.get('sessionId') or payload.get('session_id')
    # Hash non-empty session IDs with SHA-256 so we never write raw session IDs to disk.
    sid_hash = hashlib.sha256(sid.encode()).hexdigest() if isinstance(sid, str) and sid else None
    # Read the submitted prompt text (only present on `submit` events) to check against our exact test string.
    prompt = payload.get('prompt')
    # True only when the incoming prompt equals the exact harmless test sentence.
    matches = isinstance(prompt, str) and prompt.strip() == PROMPT
    # Log only schema and booleans, even when validation fails.
    # Record invocation shape: payload key names and boolean presence flags (never prompt or transcript text).
    emit({'event': event + '_invoked', 'payload_keys': keys(payload),
          'session_id_present': sid_hash is not None,
          'test_prompt_matches': matches if event == 'submit' else None,
          'transcript_path_present': bool(payload.get('transcriptPath') or payload.get('transcript_path'))})
    # Handle `submit` event: only arm the session marker if the exact test prompt was submitted.
    if event == 'submit':
        # Do not create a marker for normal user prompts.
        if not matches:
            # Record that `submit` ran for a non-test prompt and exit early.
            emit({'event': 'submit', 'status': 'test_prompt_not_matched'})
            # Return without touching MARK.
            return
        # Save the hashed session ID so the subsequent `stop` hook can confirm it belongs to the same test turn.
        MARK.write_text(json.dumps({'session_hash': sid_hash}), encoding='utf-8')
        # Log that the test prompt matched and the session marker was armed.
        emit({'event': 'submit', 'status': 'test_prompt_matched'})
        # Finish `submit` handling.
        return
    # For `stop` events, ignore if no armed test submission marker exists.
    if not MARK.exists():
        # Log why `stop` exited early without reading any transcript.
        emit({'event': 'stop', 'status': 'no_test_submission_marker'})
        # Exit early so unrelated Copilot turns are untouched.
        return
    # Load the armed session hash from MARK to verify correlation with this `stop` event.
    previous = json.loads(MARK.read_text(encoding='utf-8')).get('session_hash')
    # Refuse to inspect a transcript if the session ID is missing or does not match the armed test prompt.
    if sid_hash is None or previous != sid_hash:
        # Log that session correlation failed without exposing session IDs.
        emit({'event': 'stop', 'status': 'session_correlation_unavailable'})
        # Exit early without inspecting any file.
        return
    # Initialize the schema summary object for this correlated `stop` event.
    info = {'event': 'stop', 'payload_keys': keys(payload), 'transcript_available': False}
    # Validate any transcript path field (camelCase or snake_case) against allowed_path().
    path = allowed_path(payload.get('transcriptPath') or payload.get('transcript_path'))
    # If a valid transcript file is available, summarize its JSONL event schemas without logging values.
    if path:
        # Mark that the transcript file passed path/type/size validation.
        info['transcript_available'] = True
        # Read up to 4,000,001 bytes so we detect files that grew past the 4 MB cap mid-read.
        with path.open(encoding='utf-8') as f:
            # Read bounded text from the transcript file.
            raw = f.read(4_000_001)
        # Abort schema parsing if the file exceeded the 4 MB resource limit.
        if len(raw) > 4_000_000:
            # Record that the transcript hit the size limit.
            info['status'] = 'resource_limit'
        # Otherwise parse each JSONL line and aggregate only structural schema shapes per event `type`.
        else:
            # Map each event `type` to its count, top-level keys, nested `data` keys, and `data.content` Python types.
            shapes = {}
            # Inspect every non-empty line in the JSONL transcript.
            for line in raw.splitlines():
                # Skip blank lines in the JSONL file.
                if not line.strip():
                    # Move to the next line.
                    continue
                # Parse the JSON object for this transcript line, skipping malformed lines safely.
                try: row = json.loads(line)
                # Ignore lines that fail JSON decoding.
                except ValueError: continue
                # Ignore lines whose parsed JSON value is not a dictionary object.
                if not isinstance(row, dict): continue
                # Read the transcript event `type` field to group schema shapes by event kind.
                kind = row.get('type')
                # Sanitize `kind` to identifier-safe characters, falling back to 'unknown' if unexpected.
                if not isinstance(kind, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]{0,79}', kind):
                    # Replace non-conforming type strings with a safe placeholder label.
                    kind = 'unknown'
                # Retrieve or initialize the schema summary bucket for this event `type`.
                shape = shapes.setdefault(kind, {'count': 0, 'top_keys': [], 'data_keys': [], 'content_type': []})
                # Increment how many times this event kind appeared in the transcript.
                shape['count'] += 1
                # Merge any new top-level key names seen on this event object.
                shape['top_keys'] = sorted(set(shape['top_keys'] + keys(row)))
                # Inspect the nested `data` dict (if present) for key names only.
                data = row.get('data')
                # Merge any new key names found inside `row['data']`.
                shape['data_keys'] = sorted(set(shape['data_keys'] + keys(data)))
                # If `data` has a `content` field, record only its Python type name (e.g., 'str', 'list'), never its text.
                if isinstance(data, dict) and 'content' in data:
                    # Append the type name of `data['content']` into the sorted unique list.
                    shape['content_type'] = sorted(set(shape['content_type'] + [type(data['content']).__name__]))
            # Attach the aggregated schema map to the log output.
            info['event_shapes'] = shapes
    # If no valid transcript path was supplied or allowed, record that status.
    else:
        # Note that the transcript path was missing, outside allowlisted roots, or invalid.
        info['status'] = 'no_supported_transcript_path'
    # Append the `stop` schema summary to `capture-probe-result.jsonl`.
    emit(info)
    # Remove the single-use session correlation marker now that the test turn completed.
    MARK.unlink(missing_ok=True)


# Install `.github/hooks/ai-receipt-capture-probe.json` in `<workspace>` and reset probe state files.
def install(workspace):
    # Resolve the target workspace root directory.
    root = Path(workspace).resolve()
    # Target the VS Code Copilot workspace hooks folder.
    hooks = root/'.github'/'hooks'
    # Create `.github/hooks` if it does not already exist.
    hooks.mkdir(parents=True, exist_ok=True)
    # Use a dedicated probe hook filename so unrelated project hooks are untouched.
    target = hooks/'ai-receipt-capture-probe.json'
    # Build a cross-platform hook command entry invoking this script for `submit` or `stop`.
    def command(event):
        # Construct the Python argv list targeting this probe script with `run <event>`.
        argv = [sys.executable, str(Path(__file__).resolve()), 'run', event]
        # Return both PowerShell and bash command strings with a 30-second timeout.
        return {'type': 'command', 'powershell': '& ' + ' '.join("'" + x.replace("'", "''") + "'" for x in argv), 'bash': shlex.join(argv), 'timeoutSec': 30}
    # Define the v1 Copilot hook manifest listening on both `userPromptSubmitted` and `agentStop`.
    cfg = {'version': 1, 'hooks': {'userPromptSubmitted': [command('submit')], 'agentStop': [command('stop')]}}
    # Refuse to overwrite an existing probe config whose contents differ so manual edits aren't lost.
    if target.exists() and json.loads(target.read_text(encoding='utf-8')) != cfg:
        # Abort with a clear message instructing manual removal first.
        raise SystemExit('Existing capture probe config differs; remove it manually first.')
    # Write the hook manifest JSON formatted with 2-space indentation.
    target.write_text(json.dumps(cfg, indent=2), encoding='utf-8')
    # Clear any prior probe log and stale session marker so the new test starts clean.
    LOG.unlink(missing_ok=True)
    # Remove any leftover session correlation marker from an earlier run.
    MARK.unlink(missing_ok=True)
    # Write an initial `installed/ready` record into the fresh log file.
    emit({'event': 'installed', 'status': 'ready'})
    # Print instructions telling the developer how to trigger and inspect the probe.
    print('Installed:', target)
    # Print the exact harmless prompt that activates the capture probe.
    print('Fresh Copilot chat; submit exactly:', PROMPT)
    # Print the path to the schema-only JSONL output log.
    print('Schema-only log:', LOG)


# CLI entry point supporting `install <workspace>` and `run <submit|stop>`.
if __name__ == '__main__':
    # Set up top-level CLI parser and required subcommands.
    p = argparse.ArgumentParser()
    # Define `install` and `run` subparsers under `action`.
    sub = p.add_subparsers(dest='action', required=True)
    # Register `install <workspace>`.
    a = sub.add_parser('install'); a.add_argument('workspace')
    # Register `run <submit|stop>`.
    a = sub.add_parser('run'); a.add_argument('event', choices=['submit', 'stop'])
    # Parse CLI arguments.
    args = p.parse_args()
    # Run the interactive installer when `install` is requested.
    if args.action == 'install':
        # Write the probe hook manifest into the target workspace.
        install(args.workspace)
    # Otherwise execute the hook handler, logging only status/error class and always returning `{}`.
    else:
        # Guard hook execution so errors never break the developer's Copilot chat turn.
        try:
            # Record that the hook process started for this event.
            emit({'event': args.event + '_started'})
            # Parse the hook JSON payload from stdin.
            payload = json.load(sys.stdin)
            # Run schema inspection if the payload is a JSON dict; otherwise log non_object_payload.
            if isinstance(payload, dict): run(args.event, payload)
            # Log non-dict payloads without attempting attribute lookups.
            else: emit({'event': args.event, 'status': 'non_object_payload'})
        # Catch unexpected failures safely and log only the exception type name (never payload contents).
        except Exception as exc:
            # Best-effort append of the error type name to the schema log.
            try: emit({'event': args.event, 'status': 'error', 'error_type': type(exc).__name__})
            # Ignore secondary I/O failures while logging the error.
            except OSError: pass
            # Write only the terse error class name to stderr for host diagnostics.
            print('Capture probe:', type(exc).__name__, file=sys.stderr)
        # Always print `{}` on stdout so Copilot treats this diagnostic probe as non-blocking.
        print('{}')

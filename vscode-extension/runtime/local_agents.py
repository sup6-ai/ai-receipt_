# ==============================================================================
# File: integration/local_agents.py
# What this file does in our project:
#   Reads local session log files from installed coding-agent CLIs (Claude Code,
#   Codex, Copilot CLI, and Cursor) on an opt-in basis and converts token usage
#   and tool-call events into privacy-safe OpenTelemetry (OTLP) spans.
# What it is responsible for:
#   1. Discovering local agent log directories and executables on the host.
#   2. Safely enumerating non-symlink log files within expected root folders.
#   3. Parsing model names, timestamps, token counts, and tool names (never
#      prompts, responses, file paths, or tool arguments) into OTLP spans.
#   4. Submitting batched OTLP trace spans to the AI Receipt backend, either
#      once or continuously in `--watch` mode.
# ==============================================================================

"""Host-side, opt-in metadata reader. No prompt, response, path or tool arguments sent."""
# Import standard libraries: `argparse` for CLI flags, `hashlib` for deterministic span/trace IDs,
# `json` for parsing JSONL logs, `os` for env vars, `shutil` for checking CLI binaries on PATH,
# `time` for polling intervals, and `urllib.request` (standard HTTP client module).
import argparse, hashlib, json, os, shutil, time, urllib.request
# Import `datetime` and `timezone` to parse ISO-8601 timestamps into Unix nanoseconds.
from datetime import datetime, timezone
# Import `Path` for safe filesystem path discovery and containment checks.
from pathlib import Path


# Define `digest(*parts)` to create a deterministic SHA-256 hex string from arbitrary parts;
# we use this to generate stable `traceId` and `spanId` values without leaking raw session names.
def digest(*parts):
    # Serialize `parts` deterministically as JSON and return its SHA-256 hex digest.
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


# Define `discover(home=None)` to map each supported agent name to its candidate log folders,
# log file glob pattern, and CLI executable name.
def discover(home=None):
    # Resolve the user home directory, OS config/roaming app-data dir, and local app-data dir.
    h = Path(home or Path.home())
    # Locate the OS application-data directory (`APPDATA` on Windows, `~/.config` on Unix).
    app = Path(os.getenv('APPDATA', str(h / '.config')))
    # Locate the local application-data directory (`LOCALAPPDATA` on Windows, `~/.local/share` on Unix).
    local = Path(os.getenv('LOCALAPPDATA', str(h / '.local/share')))
    # Respect `CLAUDE_CONFIG_DIR` override when looking for Claude Code transcripts.
    claude = Path(os.getenv('CLAUDE_CONFIG_DIR', str(h / '.claude')))
    # Respect `CODEX_HOME` override when looking for Codex rollout logs.
    codex = Path(os.getenv('CODEX_HOME', str(h / '.codex')))
    # Return the registry mapping each agent ID to `(candidate_roots, glob_pattern, cli_binary)`.
    return {
        'claude': ([claude/'projects', app/'Claude/projects'], '**/*.jsonl', 'claude'),
        'codex': ([codex/'sessions', codex/'archived_sessions', local/'Codex/sessions'], '**/rollout-*.jsonl', 'codex'),
        'copilot': ([h/'.copilot/session-state', app/'copilot/session-state'], '**/events.jsonl', 'copilot'),
        'cursor': ([h/'.cursor/projects', app/'Cursor/projects'], '**/agent-transcripts/**/*.jsonl', 'cursor-agent'),
        'gemini': ([h/'.gemini/tmp'], '**/chats/session-*.json', 'gemini'),
        'opencode': ([Path(os.getenv('XDG_DATA_HOME', str(h/'.local/share')))/'opencode', app/'opencode'], 'opencode.db', 'opencode'),
    }


# Define `files(roots, pattern)` to safely yield matching log files inside `roots`;
# we need symlink and path-containment checks so crafted symlinks cannot escape log directories.
def files(roots, pattern):
    # Track resolved paths already yielded so overlapping root locations are not double-counted.
    seen=set()
    # Iterate through each candidate log root directory for the agent.
    for root in roots:
        # Skip candidate paths that do not exist or are not directories.
        if not root.is_dir():
            # Move on to the next candidate root directory.
            continue
        # Search recursively for files matching the agent's log glob pattern.
        for p in root.glob(pattern):
            # Guard filesystem stat/resolve calls against permission or broken-link errors.
            try:
                # Resolve the real path of the matched entry to verify containment and deduplication.
                resolved=p.resolve()
                # Skip symlinks, paths escaping `root`, already-seen files, and non-regular files.
                if p.is_symlink() or not resolved.is_relative_to(root.resolve()) or resolved in seen or not p.is_file():
                    # Ignore unsafe, duplicate, or non-file entries.
                    continue
                # Record the resolved path so it will not be processed again.
                seen.add(resolved)
                # Yield the validated log file path to the caller.
                yield p
            # Skip any entry whose metadata cannot be read due to transient OS errors.
            except OSError:
                # Continue scanning remaining files cleanly.
                continue


# Define `n(obj, key)` to safely extract a non-negative 64-bit signed integer token count;
# we use `type(v) is int` to reject booleans (`isinstance(True, int)` is True in Python).
def n(obj, key):
    # Look up the field value in the dictionary.
    v=obj.get(key)
    # Return `v` only if it is an exact `int` within `[0, 2^63)`, otherwise return None.
    return v if type(v) is int and 0 <= v < 2**63 else None


# Define `timestamp(value)` to convert an ISO-8601 timezone-aware timestamp string into
# integer Unix nanoseconds (as a string, matching OTLP JSON protobuf encoding).
def timestamp(value):
    # Guard against malformed, naive, or out-of-range timestamp values.
    try:
        # Reject non-string timestamp values immediately.
        if not isinstance(value,str):
            # Return None when no valid timestamp string is present.
            return None
        # Parse the ISO-8601 string, normalizing trailing `'Z'` to UTC `'+00:00'`.
        d=datetime.fromisoformat(value.replace('Z','+00:00'))
        # Require timezone information so naive local times are not misinterpreted as UTC.
        if d.tzinfo is None:
            # Return None for ambiguous naive timestamps.
            return None
        # Convert the datetime to integer nanoseconds since Unix epoch and stringify for OTLP JSON.
        return str(int(d.timestamp()*1e9))
    # Return None on invalid ISO strings or timestamp conversion overflows.
    except (ValueError, OverflowError, OSError):
        # Signal missing/invalid timestamp cleanly.
        return None


# Define `safe_label(v)` to sanitize model and tool names before sending them to the backend;
# this prevents accidental leakage of free text, file paths, commands, or arguments.
def safe_label(v):
    # Only short identifiers, not free text, paths, commands or arguments.
    # Import `re` locally for identifier character-class validation.
    import re
    # Allow only short identifier strings (1-120 chars of alphanumerics and `_.:@-`); otherwise return `'Unknown'`.
    return v if isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_.:@-]{1,120}',v) else 'Unknown'


# Define `parse(agent, path)` to extract sanitized chat-usage and tool-execution OTLP spans
# from a single local agent JSONL log file.
def parse(agent, path):
    # Skip abnormally huge files (>64 MiB) to bound memory usage and parse latency.
    if path.stat().st_size > 64*1024*1024:
        # Return an empty span list for oversized files.
        return []
    # Store spans keyed by `spanId` so duplicate/streaming updates deduplicate cleanly.
    records={}
    # Derive a session identifier from the filename (or parent folder for Copilot's `events.jsonl`).
    session=path.stem if agent!='copilot' else path.parent.name
    # Hash `(agent, session)` into a 32-hex-char OTLP `traceId` without exposing the local path/name.
    trace=digest(agent,session)[:32]
    # Track the latest active model name seen in the session (for events that omit model).
    model='Unknown'
    # Track the previous cumulative token tuple in Codex logs to compute per-turn deltas.
    previous=None
    # Define helper `add(...)` to build, deduplicate, and store an OTLP span record.
    def add(key, ts, op, model=None, counts=None, tool=None):
        # Ignore events without a valid timestamp because OTLP spans require `startTimeUnixNano`.
        if ts is None:
            # Skip span creation when timestamp is unavailable.
            return
        # Initialize mandatory GenAI semantic convention attributes for operation and conversation trace.
        attrs={'gen_ai.operation.name':op,'gen_ai.conversation.id':trace}
        # Attach a sanitized model identifier when provided.
        if model is not None:
            # Store the validated model label under `gen_ai.response.model`.
            attrs['gen_ai.response.model']=safe_label(model)
        # Attach a sanitized tool name when recording a tool execution span.
        if tool is not None:
            # Store the validated tool label under `gen_ai.tool.name`.
            attrs['gen_ai.tool.name']=safe_label(tool)
        # Attach any non-None token count attributes (input, output, cache read, cache creation).
        if counts:
            # Pair each token count slot with its corresponding attribute name.
            for k,v in zip(('input_tokens','output_tokens','cache_read_tokens','cache_creation_tokens'),counts):
                # Only record token metrics that were actually present and valid integers.
                if v is not None:
                    # Set the integer metric attribute on the span.
                    attrs[k]=v
        # Derive a deterministic 16-hex-char OTLP `spanId` for this event within the session.
        sid=digest(agent,session,key)[:16]
        # For repeated streaming `chat` usage records with the same `spanId`, keep the highest `output_tokens`.
        if sid in records and counts and op=='chat':
            # Look up the previously stored `output_tokens` value for this span, if any.
            old=next((a['value'].get('intValue') for a in records[sid]['attributes'] if a['key']=='output_tokens'),None)
            # Do not overwrite a higher recorded output token count with a smaller or missing one.
            if old is not None and (counts[1] is None or counts[1]<old):
                # Keep the existing record with the larger output count.
                return
        # Store (or update) the formatted OTLP span dictionary under its `spanId`.
        records[sid]={'name':op,'traceId':trace,'spanId':sid,'startTimeUnixNano':ts,'attributes':[attr(k,v) for k,v in attrs.items()]}
    # Open the JSONL log file using UTF-8 with replacement characters for resilience.
    with path.open(encoding='utf-8',errors='replace') as f:
        # Read the file line by line with 0-based line indices for fallback span keys.
        for idx,line in enumerate(f):
            # Skip lines without a trailing newline so we do not parse half-written lines mid-flush.
            if not line.endswith('\n'):
                # Wait for the line to finish writing on a subsequent poll.
                continue # retry partially written records
            # Parse the single JSONL line; skip malformed lines safely.
            try:
                # Decode the JSON object from this log line.
                e=json.loads(line)
            # Ignore invalid JSON lines (for example, truncated or corrupted entries).
            except ValueError:
                # Continue to the next log line.
                continue
            # Ensure the decoded JSON entry is a dictionary object before reading keys.
            if not isinstance(e,dict):
                # Skip non-object JSON lines (e.g., arrays or primitives).
                continue
            # Extract the raw timestamp string from the event.
            ts=timestamp(e.get('timestamp'))
            # Extract the event type tag used by Claude/Codex/Copilot schemas.
            kind=e.get('type')
            # Extract nested `message` dict (Claude/Cursor), defaulting None to `{}`.
            m=e.get('message') or {}
            # Extract nested `payload` dict (Codex), defaulting None to `{}`.
            p=e.get('payload') or {}
            # Extract nested `data` dict (Copilot), defaulting None to `{}`.
            d=e.get('data') or {}
            # Guard against unexpected non-dict values in `message`, `payload`, or `data`.
            if not all(isinstance(x,dict) for x in (m,p,d)):
                # Skip entries with malformed nested container types.
                continue
            # Handle Claude Code assistant turn events containing token usage metadata.
            if agent=='claude' and kind=='assistant':
                # Read the usage sub-dictionary and pick a stable message/event key for deduplication.
                u=m.get('usage') or {}
                # Prefer the message ID, then event UUID, then line index as the span deduplication key.
                key=m.get('id') or e.get('uuid') or idx
                # Only emit a `chat` span when `usage` is a non-empty dictionary.
                if isinstance(u,dict) and u:
                    # Extract input, output, cache-read, and cache-creation token counts safely.
                    i,o,r,w=[n(u,k) for k in ('input_tokens','output_tokens','cache_read_input_tokens','cache_creation_input_tokens')]
                    # Sum base input tokens plus cached input tokens into total input tokens when `i` is valid.
                    total=i+(r or 0)+(w or 0) if i is not None else None
                    # Record the `chat` span with sanitized model and token metrics.
                    add(['usage',key],ts,'chat',m.get('model','Unknown'),(total,o,r,w))
            # Handle tool-invocation blocks inside Claude assistant messages or Cursor assistant turns.
            if agent=='claude' and kind=='assistant' or agent=='cursor' and e.get('role')=='assistant':
                # Inspect each content block inside `message.content`.
                for j,b in enumerate(m.get('content') or []):
                    # Check whether the content block represents a `tool_use` invocation.
                    if isinstance(b,dict) and b.get('type')=='tool_use':
                        # Cursor logs often lack timestamps: file mtime is explicitly approximate.
                        # Use event timestamp if available, or fall back to file mtime_ns for Cursor.
                        t=ts or (str(path.stat().st_mtime_ns) if agent=='cursor' else None)
                        # Record an `execute_tool` span with only the sanitized tool name (never arguments).
                        add(['tool',b.get('id') or [idx,j]],t,'execute_tool',tool=b.get('name'))
            # Handle Codex CLI rollout JSONL events.
            if agent=='codex':
                # Update the active model when a `turn_context` event declares one.
                if kind=='turn_context':
                    # Fall back to the previously known model if `model` is absent.
                    model=p.get('model',model)
                # Extract incremental token usage from Codex cumulative `token_count` events.
                if kind=='event_msg' and p.get('type')=='token_count':
                    # Read the `info` object and its `total_token_usage` / `last_token_usage` sub-objects.
                    info=p.get('info') or {}
                    # Read cumulative token counters across the session so far.
                    total=info.get('total_token_usage') or {}
                    # Read `last_token_usage` (retained for schema completeness).
                    last=info.get('last_token_usage') or {}
                    # Skip if `total_token_usage` is missing or not a dict.
                    if not isinstance(total,dict) or not total:
                        # Continue to next log line.
                        continue
                    # Extract current cumulative `(input, output, cached_input)` counts.
                    now=tuple(n(total,k) for k in ('input_tokens','output_tokens','cached_input_tokens'))
                    # Skip duplicate `token_count` events whose cumulative totals have not changed.
                    if now==previous:
                        # Avoid double-counting unchanged cumulative snapshots.
                        continue
                    # Compute per-event token deltas relative to `previous` (guarding against resets).
                    counts=tuple(v-(old or 0) if v is not None and (old is None or v>=old) else None for v,old in zip(now,previous or (None,)*3))
                    # Save `now` as the baseline for the next `token_count` event.
                    previous=now
                    # Emit a `chat` span only if at least one token delta is strictly positive.
                    if any(v is not None and v>0 for v in counts):
                        # Record the delta counts (with 0 cache_creation_tokens) under the active model.
                        add(['usage',idx],ts,'chat',info.get('model',model),(*counts,0))
                # Record tool executions from Codex `response_item` call events.
                if kind=='response_item' and p.get('type') in ('function_call','custom_tool_call','local_shell_call'):
                    # Emit an `execute_tool` span using the tool name or call type label.
                    add(['tool',p.get('call_id') or idx],ts,'execute_tool',tool=p.get('name') or p.get('type'))
            # Handle GitHub Copilot CLI `events.jsonl` session events.
            if agent=='copilot':
                # Capture the initial selected model when a Copilot session starts.
                if kind=='session.start':
                    # Update tracked model if `selectedModel` is provided.
                    model=d.get('selectedModel',model)
                # Update tracked model if the user switches models mid-session.
                if kind=='session.model_change':
                    # Record the newly selected model name.
                    model=d.get('newModel',model)
                # Update tracked model when auto-mode resolves a concrete model.
                if kind=='session.auto_mode_resolved':
                    # Record the model chosen by auto-mode.
                    model=d.get('chosenModel',model)
                # Emit a `chat` span for each Copilot `session.usage_record` event.
                if kind=='session.usage_record':
                    # Read nested `usage` dict if present, otherwise read counts directly from `data`.
                    u=d.get('usage') or d
                    # Record model and all four Copilot token counters cleanly.
                    add(['usage',e.get('id') or idx],ts,'chat',u.get('model',model),tuple(n(u,k) for k in ('inputTokens','outputTokens','cacheReadTokens','cacheWriteTokens')))
                # Emit `execute_tool` spans for tool requests inside Copilot assistant messages.
                if kind=='assistant.message':
                    # Loop over each tool request descriptor in `toolRequests`.
                    for j,b in enumerate(d.get('toolRequests') or []):
                        # Verify each request item is a dict before reading its ID and tool name.
                        if isinstance(b,dict):
                            # Record the tool execution span without any arguments.
                            add(['tool',b.get('toolCallId') or b.get('id') or [idx,j]],ts,'execute_tool',tool=b.get('name'))
    # Return the list of deduplicated OTLP span dicts parsed from this log file.
    return list(records.values())


# Define `attr(k, v)` to format a key-value pair into an OTLP `KeyValue` JSON attribute object.
def attr(k,v):
    # Encode Python `int` values as `intValue` and all other values as `stringValue`.
    return {'key':k,'value':{'intValue' if type(v) is int else 'stringValue':v}}


# Define `send(agent, spans, endpoint, profile)` to upload parsed spans to the backend
# OTLP trace ingestion endpoint in batches of 200 spans.
def send(agent, spans, endpoint, profile):
    # Import `load` and `request` from `client` so authentication and TLS config match the rest of the agent.
    from client import load,request
    # Load the user's device configuration (server URL and bearer token).
    cfg=load()
    # Tag the OTLP resource with a service name identifying the local agent log source.
    attrs={'service.name':agent+'-local-log'}
    # Chunk `spans` into batches of up to 200 spans per HTTP request to stay well within payload limits.
    for i in range(0,len(spans),200):
        # Construct an OTLP `ExportTraceServiceRequest`-compatible JSON payload for this batch.
        body={'resourceSpans':[{'resource':{'attributes':[attr(k,v) for k,v in attrs.items()]},'scopeSpans':[{'spans':spans[i:i+200]}]}]}
        # Post the batch to `/otel/v1/traces` with a 15-second timeout.
        request('/otel/v1/traces',body,cfg,timeout=15)


# Define `main()` as the CLI entry point for discovering agent logs and running one-shot
# or continuous (`--watch`) metadata collection.
def main():
    # Create the CLI argument parser.
    ap=argparse.ArgumentParser()
    # Add `--discover` flag to print detected agent log directories and CLI binaries without sending data.
    ap.add_argument('--discover',action='store_true')
    # Add `--agents` option accepting one or more supported local log readers.
    ap.add_argument('--agents',nargs='+',choices=['claude','codex','copilot','cursor'])
    # Add `--watch` flag to poll continuously every 10 seconds for updated log files.
    ap.add_argument('--watch',action='store_true')
    # Add `--endpoint` option specifying the default local OTLP collector URL.
    ap.add_argument('--endpoint',default='http://127.0.0.1:8000/otel/v1/traces')
    # Register optional organisational profile flags (`org`, `dept`, `team`, `member`, `project`).
    for k in ('org','dept','team','member','project'):
        # Default each profile attribute to `'Unassigned'` when omitted.
        ap.add_argument('--'+k,default='Unassigned')
    # Parse all CLI arguments.
    args=ap.parse_args()
    # Discover candidate log paths and executables on the current machine.
    registry=discover()
    # Cache `(file_size, mtime_ns)` signatures per path so unchanged log files are skipped in watch mode.
    state={}
    # Run discovery output if `--discover` was requested or no `--agents` were specified.
    if args.discover or not args.agents:
        # Print status for every agent in the discovery registry.
        for agent,(roots,pattern,exe) in registry.items():
            # Check whether at least one candidate log directory exists for this agent.
            found=any(r.is_dir() for r in roots)
            # Check whether the agent's CLI executable is available on `PATH`.
            cli=bool(shutil.which(exe))
            # Display log directory presence, PATH availability, and whether a log parser is implemented.
            print(f'{agent}: log directory={found}, CLI on PATH={cli}, reader={agent in ("claude","codex","copilot","cursor")}')
        # Exit after printing discovery results if the user did not ask to ingest any `--agents`.
        if not args.agents:
            # Stop without entering the ingestion polling loop.
            return
    # Run the ingestion loop (executes once unless `--watch` is set).
    while True:
        # Process each requested agent reader in order.
        for agent in args.agents:
            # Look up the candidate log directories and glob pattern for `agent`.
            roots,pattern,_=registry[agent]
            # Track how many metadata span records were submitted for this agent during this pass.
            sent=0
            # Enumerate validated, non-symlink log files for this agent.
            for p in files(roots,pattern):
                # Guard file reading and HTTP submission per file so one bad file does not stop others.
                try:
                    # Stat the file to obtain its size and nanosecond modification timestamp.
                    st=p.stat()
                    # Build a change-detection signature from file size and mtime_ns.
                    signature=(st.st_size,st.st_mtime_ns)
                    # Skip files whose size and modification time have not changed since the last pass.
                    if state.get(p)==signature:
                        # Move on to the next log file without re-parsing or re-sending.
                        continue
                    # Parse the log file into privacy-safe OTLP spans.
                    rows=parse(agent,p)
                    # Submit the parsed spans to the backend using the configured device credentials.
                    send(agent,rows,args.endpoint,{k:getattr(args,k) for k in ('org','dept','team','member','project')})
                    # Record the file signature only after parsing and sending succeed so failures retry.
                    state[p]=signature
                    # Accumulate the number of submitted spans for summary logging.
                    sent+=len(rows)
                # Catch expected file/parse/data errors per file and log only the exception class name.
                except (OSError,ValueError,TypeError,AttributeError) as exc:
                    # Print a safe retry notice without leaking paths or file contents.
                    print(f'{agent}: skipped/retry ({type(exc).__name__})')
            # Print a flushed progress summary for this agent pass.
            print(f'{agent}: {sent} metadata records submitted',flush=True)
        # Break out of the loop after one pass if `--watch` was not enabled.
        if not args.watch:
            # Finish single-shot execution cleanly.
            break
        # Sleep 10 seconds before polling log files again in watch mode.
        time.sleep(10)

# Invoke `main()` when this module is run directly as a script.
if __name__=='__main__':
    # Start the local agent metadata reader CLI.
    main()

# ==============================================================================
# File: integration/auto_cache.py
# What this file does in our project:
#   Implements automatic, privacy-safe capture and lookup of completed,
#   standalone Copilot prompt/answer turns triggered by editor/CLI hooks.
# What it is responsible for:
#   1. Validating hook payloads, workspace scope, and Copilot transcript paths
#      to prevent path traversal and out-of-scope caching.
#   2. Incrementally parsing JSONL transcripts within a strict byte budget and
#      verifying that a turn finished cleanly without tools, subagents, or errors.
#   3. Binding prompt submissions to the active user/org/device so a stop event
#      cannot publish an answer under a different account, and recording when a
#      user rejects a cached reuse suggestion.
#   4. Publishing verified answers to the private/team cache (and indexing them
#      for semantic lookup), with an encrypted local-cache fallback.
# ==============================================================================
"""Automatic private capture of completed Copilot answers. Team sharing is separate.
Read only the transcript supplied by the active hook; unknown shapes fail open.
"""
# Standard-library imports:
# - json: parses JSONL transcript lines and serializes pending-turn marker files.
import json
# - os: accesses environment variables, case-normalized paths, and atomic file operations.
import os
# - re: validates session IDs and event-type names against safe allowlist patterns.
import re
# - sys: imported for system-level runtime compatibility in hook execution.
import sys
# - time: handles bounded retry delays and 24-hour TTL checks for pending submissions.
import time
# - tempfile: creates secure temporary files for atomic submission-marker writes.
import tempfile
# Project imports:
# - HOME: base AI Receipt state directory for debug logs and pending turn markers.
from client import HOME
# - Path: object-oriented filesystem path checks (is_absolute, resolve, is_relative_to).
from pathlib import Path
# - fingerprint: deterministic SHA-256 hashing for cache scopes, session IDs, and prompt bindings.
from analysis_rules import fingerprint
# - SECRET: regex detector that blocks prompts or answers containing secrets/credentials.
from features import SECRET
# - lookup, remember: encrypted local-cache read/write fallbacks when server publishing fails.
from local_cache import lookup, remember

# General standalone response candidates. The transcript contract, secret
# check, opt-in, workspace scope and user review replace topic allowlists.
# Constant model tag identifying the v2 standalone Copilot answer cache schema/source.
_CACHE_MODEL = 'copilot-standalone-answer-v2'


# Determines whether `prompt` is a valid standalone candidate (non-empty string without secrets).
# We need this compatibility helper instead of hard-coded topic lists so safe prompts are allowed uniformly.
def topic(prompt):
    """Compatibility helper: no predefined subjects or question grammar."""
    # Reject non-strings, whitespace-only prompts, or prompts matching any secret/credential pattern.
    if not isinstance(prompt,str) or not prompt.strip() or SECRET.search(prompt):return None
    # Return the generic 'standalone' category tag for any clean prompt.
    return 'standalone'


# Computes a deterministic workspace-and-user cache key from server URL, org, user, resolved cwd, and topic name.
# We need this so cached answers stay isolated per user/organization/workspace and never leak across projects.
def scope(config, payload, name):
    # Read the current working directory from the hook payload.
    cwd = payload.get('cwd')
    # Refuse to build a scope key if `cwd` is missing or not an absolute path (prevents ambiguous relative keys).
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        # Signal caller that workspace scope cannot be safely determined.
        return None
    # Hash the identity tuple plus normalized resolved workspace path and topic name into a single scope key.
    return fingerprint([config['url'], config['user'].get('org_id'),config['user']['id'],
                        os.path.normcase(str(Path(cwd).resolve())), name])


# Checks whether the user's configuration and current hook payload are eligible for caching.
# We need this gate to honor opt-out settings and exclude turns with attached files, references, or subagents.
def eligible(config, payload):
    # Require an active auth token, private reuse enabled (default True), and zero context-heavy attachments/agent IDs.
    return bool(
        config.get('token')
        and config.get('private_reuse_enabled', True)
        and not any(
            payload.get(x) for x in (
                'attachments',
                'references',
                'files',
                'agent_id',
                'agentId',
                'parentAgentId',
                'parent_agent_id'
            )
        )
    )


# Validates and resolves the transcript file path from `payload` to an allowed Copilot transcript location.
# We need strict validation here because `transcript_path` comes from hook input and must not read arbitrary files.
def path_for(payload, debug=lambda msg: None):
    # Import `discover` lazily to locate known local Copilot session directories without circular imports.
    from local_agents import discover

    # Support both snake_case (`session_id`) and camelCase (`sessionId`) hook field conventions.
    sid = payload.get("session_id") or payload.get("sessionId")
    # Support both snake_case (`transcript_path`) and camelCase (`transcriptPath`) hook field conventions.
    value = payload.get("transcript_path") or payload.get("transcriptPath")

    # Validate that `sid` is a safe alphanumeric/underscore/hyphen ID (1-160 chars) to prevent path injection.
    if not isinstance(sid, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,160}", sid
    ):
        # Log the reason (without exposing sensitive data) and abort path resolution.
        debug("Invalid session ID")
        # Return None so the caller skips caching safely.
        return None

    # Ensure a non-empty string transcript path was provided in the payload.
    if not isinstance(value, str) or not value:
        # Log that the transcript path is absent.
        debug("Missing transcript path")
        # Return None so caching fails open.
        return None

    # Wrap the raw path string in a Path object for safe structural inspection.
    path = Path(value)

    # Reject relative paths and any path containing parent-directory traversal (`..`).
    if not path.is_absolute() or ".." in path.parts:
        # Log the structural path rejection.
        debug("Expected an absolute local file path")
        # Return None to prevent reading outside expected directories.
        return None

    # Modern Copilot transcript locations
    # Fetch the discovered Copilot CLI/agent transcript root directories.
    roots = list(discover()["copilot"][0])

    # If the user configured a custom COPILOT_HOME, include its `session-state` subdirectory as a valid root.
    if os.getenv("COPILOT_HOME"):
        # Append the custom session-state folder to the allowlisted modern roots.
        roots.append(
            Path(os.environ["COPILOT_HOME"]) / "session-state"
        )

    # Check if the path matches the modern Copilot layout: `<root>/<session_id>/events.jsonl`.
    modern = any(
        path == root / sid / "events.jsonl"
        for root in roots
    )

    # Older VS Code transcript locations
    # Read Windows APPDATA to check legacy VS Code Copilot Chat transcript directories.
    appdata = os.getenv("APPDATA")

    # Check if the path matches legacy VS Code storage: `%APPDATA%/Code.../User/.../github.copilot-chat/transcripts/<sid>.jsonl`.
    legacy = (
        appdata
        and path.parent.name.lower() == "transcripts"
        and path.parent.parent.name.lower() == "github.copilot-chat"
        and path.name == sid + ".jsonl"
        and any(
            path.is_relative_to(Path(appdata) / app / "User")
            for app in ("Code", "Code - Insiders")
        )
    )

    # Reject any transcript path that does not match either the modern or legacy allowlisted layouts.
    if not (modern or legacy):
        # Log only structural booleans (never the raw path) to aid debugging without leaking paths.
        debug(
            f"Unsupported location: events={path.name == 'events.jsonl'}, "
            f"session folder matches={path.parent.name == sid}"
        )
        # Return None because the file is outside known transcript locations.
        return None

    # Verify on disk that the path is a real regular file and not a symlink/junction redirect.
    try:
        # `strict=True` ensures the file exists; comparing `resolve()` to `path` rejects symlinks/reparse points.
        if path.resolve(strict=True) != path or not path.is_file():
            # Log that the path was redirected or is not a regular file.
            debug("Redirected path or non-file")
            # Return None to avoid following symlinks outside allowlisted roots.
            return None

        # Return the validated transcript Path ready for reading.
        return path

    # Catch filesystem permission errors, symlink loops, or invalid path errors cleanly.
    except (OSError, RuntimeError, ValueError) as exc:
        # Log only the exception class name so no sensitive filesystem details leak into logs.
        debug("Cannot open transcript: " + type(exc).__name__)
        # Fail open by returning None.
        return None


# Reads and validates a completed, tool-free prompt/answer exchange from the Copilot JSONL transcript.
# We need this strict validator so we only cache clean, standalone exchanges (latest turn for private, single-turn for team sharing).
def read_turn(payload, debug=lambda msg: None, latest=False):

    # Local helper to log a non-sensitive skip reason and return None consistently across all checks.
    def skip(reason):
        # Emit the diagnostic reason via the caller-supplied debug logger.
        debug("Cache skipped - " + reason)
        # Signal that no cacheable turn could be extracted.
        return None

    # Resolve and security-check the transcript file path from the hook payload.
    path = path_for(payload, debug)

    # Stop immediately if the transcript path is invalid, missing, or outside allowed folders.
    if path is None:
        # Log that the transcript cannot be accessed and exit.
        return skip("Transcript no longer available")

    # Read JSONL incrementally instead of refusing a long conversation solely
    # because its total file size grew. Keep only the header and latest turn.
    # A configurable per-event/per-turn resource budget protects the hook.
    try:
        # Read the max allowed byte budget per event/turn (default 4 MB) from the environment.
        budget = int(os.environ.get('AI_RECEIPT_TRANSCRIPT_TURN_BYTES', '4000000'))
        # Reject non-positive budgets so the hook cannot hang or behave unpredictably.
        if budget < 1:
            # Skip caching when the configured resource budget is invalid.
            return skip('Invalid transcript resource budget')
        # Stores the first event row (`session.start`) so we can still validate session metadata when `latest=True`.
        header_row = None
        # Accumulates parsed JSONL event dicts for the turn being evaluated.
        rows = []
        # Tracks total raw byte size of events accumulated for the current turn.
        size = 0
        # Flags if the current turn's accumulated size exceeded `budget`.
        overflow = False
        # Tracks whether a `user.message` event has already been encountered (for single-turn mode).
        seen_user = False
        # Open the transcript in binary mode so `readline(budget + 1)` enforces exact byte limits.
        with path.open('rb') as f:
            # Stream the transcript line by line until EOF.
            while True:
                # Read at most `budget + 1` bytes so an oversized single event is detected without reading gigabytes.
                line = f.readline(budget + 1)
                # Break out of the loop at end-of-file.
                if not line:
                    # Finished reading the transcript file.
                    break
                # Reject any single JSONL event larger than the resource budget.
                if len(line) > budget:
                    # Abort parsing to protect hook memory and latency.
                    return skip('Transcript event exceeds resource budget')
                # Ignore blank/whitespace-only lines in the JSONL stream.
                if not line.strip():
                    # Move on to the next line.
                    continue
                # Decode UTF-8 (stripping optional BOM) and parse the JSON event object.
                row = json.loads(line.decode('utf-8-sig'))
                # Verify every event row is a dict with a string `type` and a dict `data` payload.
                if not isinstance(row, dict) or not isinstance(row.get('type'), str) or not isinstance(row.get('data'), dict):
                    # Fail open on unknown or malformed event structures.
                    return skip('Unsupported event format')
                # Capture the very first event row as the session header.
                if header_row is None:
                    # Save reference to the first row.
                    header_row = row
                # Detect the start of a user turn to reset or enforce single-turn boundaries.
                if row['type'] == 'user.message':
                    # In `latest=True` mode (private capture), discard earlier turns and keep only the header plus the new turn.
                    if latest:
                        # Reset `rows` to start fresh from `header_row` (unless this row itself is `header_row`).
                        rows = [header_row] if row is not header_row else []
                        # Reset byte counter for the newly started turn.
                        size = 0
                        # Clear any overflow flag from earlier turns that we are discarding.
                        overflow = False
                    # In strict standalone mode (`latest=False`, used for team sharing), reject multi-turn transcripts.
                    elif seen_user:
                        # Multiple user messages mean the answer may depend on prior chat context.
                        return skip('More than one user message')
                    # Mark that we have seen at least one user message.
                    seen_user = True
                # Add the byte length of this event line to the current turn's running total.
                size += len(line)
                # If the current turn exceeds `budget`, mark `overflow` and stop appending rows for this turn.
                if size > budget:
                    # Record overflow; if another `user.message` starts later in `latest=True` mode, this resets.
                    overflow = True
                    # Skip storing this oversized event in memory.
                    continue
                # Append the validated event dict to the active turn buffer.
                rows.append(row)
        # If the final/latest turn itself exceeded the byte budget, skip caching it.
        if overflow:
            # Abort because the turn we actually want to capture is too large.
            return skip('Latest turn exceeds resource budget')
    # Catch file I/O, JSON parsing, integer conversion, or UTF-8 decoding failures cleanly.
    except (OSError, ValueError, UnicodeError) as exc:
        # Log only the exception type name and fail open.
        return skip(type(exc).__name__)

    # Shape-only diagnostics: no prompt, response, full paths or credentials.
    # Build a safe summary dictionary counting how many events of each type were seen.
    shapes = {}
    # Iterate through the kept rows to count safe event type names.
    for r in rows:
        # Ensure the row is a dict before inspecting `type`.
        if isinstance(r, dict):
            # Extract the event type label.
            k = r.get('type')
            # Only record event type names matching a safe identifier pattern so arbitrary strings never reach logs.
            if isinstance(k, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', k):
                # Increment the count for event type `k`.
                shapes[k] = shapes.get(k, 0) + 1
    # Log the sorted JSON summary of event counts for debugging hook behavior.
    debug('Transcript event counts: ' + json.dumps(shapes, sort_keys=True))
    # Double-check that `rows` is non-empty and every entry has the expected `{type: str, data: dict}` shape.
    if not rows or any(
        not isinstance(r, dict)
        or not isinstance(r.get("type"), str)
        or not isinstance(r.get("data"), dict)
        for r in rows
    ):
        # Abort if the transcript was empty or structurally invalid.
        return skip("Empty or unsupported event format")

    # Extract an ordered list of event type names for easy sequence inspection.
    kinds = [r["type"] for r in rows]
    # Extract the data dictionary of the first event (expected to be `session.start`).
    header = rows[0]["data"]

    # Validate conversation identity
    # Ensure the transcript begins with a version-1 `session.start` header.
    if kinds[0] != "session.start" or header.get("version") != 1:
        # Reject unfamiliar or unsupported transcript formats.
        return skip("Unsupported session header or version")

    # Confirm the transcript's recorded `sessionId` matches the hook payload's session ID.
    if header.get("sessionId") != (payload.get("session_id") or payload.get("sessionId")):
        # Prevent cross-session transcript mix-ups.
        return skip("Session ID mismatch")

    # Private reuse can capture the latest completed text-only exchange, even in
    # an existing chat. Team sharing retains the stricter standalone rule.
    if latest:
        # Locate indices of `user.message` events remaining in `rows`.
        user_indices = [i for i,k in enumerate(kinds) if k == 'user.message']
        # Reject if no user prompt exists in the transcript.
        if not user_indices:
            # Cannot cache an answer without a user prompt.
            return skip('No user message')
        # Slice `rows` starting at the final `user.message` so only the last turn is evaluated below.
        rows = rows[user_indices[-1]:]
        # Recompute `kinds` to align with the sliced `rows`.
        kinds = [r['type'] for r in rows]

    # Reject incomplete responses
    # Read the hook's stop reason (supporting both camelCase and snake_case keys).
    stop = payload.get("stopReason", payload.get("stop_reason"))

    # Refuse turns that stopped abnormally or contain any abort/error events.
    if stop not in (None, "end_turn") or any(
        r["type"] in ("abort", "session.error")
        or r["data"].get("aborted")
        for r in rows
    ):
        # Incomplete or errored turns must never be cached.
        return skip("Interrupted or failed turn")

    # Avoid caching context-dependent tool responses
    # Reject turns containing any tool call, external tool, or subagent lifecycle events.
    if any(
        k.startswith(("tool.", "external_tool.", "subagent."))
        for k in kinds
    ):
        # Tool/subagent outputs depend on live workspace/external state and are unsafe to reuse.
        return skip("Tool or subagent activity")

    # Count how many `user.message` events appear in the evaluated slice.
    users = kinds.count("user.message")
    # Find indices of all `assistant.message` events that have non-empty string content.
    reply_indices = [i for i, r in enumerate(rows) if r['type'] == 'assistant.message' and isinstance(r['data'].get('content'), str) and r['data']['content'].strip()]
    # Count the number of non-empty assistant reply chunks.
    replies = len(reply_indices)

    # Require exactly 1 user prompt, at least 1 reply, and (for strict team sharing) exactly 1 reply event.
    if users != 1 or replies == 0 or (not latest and replies != 1):
        # Skip if the turn shape does not represent a clean single exchange.
        return skip(
            f"Expected one exchange, users={users}, replies={replies}"
        )

    # Index of the single user prompt event.
    i = kinds.index("user.message")
    # Index of the last non-empty assistant reply event.
    j = reply_indices[-1]
    # Reject if any assistant message requested tools, referenced a parent tool call, or came from a nested agent.
    if any(r["type"] == "assistant.message" and (r["data"].get("toolRequests") or r["data"].get("parentToolCallId") or r.get("agentId")) for r in rows):
        # Tool requests or nested agent messages indicate non-standalone work.
        return skip("Tool requests or nested agent reply")

    # Ensure the user message strictly precedes the final assistant message.
    if i >= j:
        # Reject out-of-order transcript events.
        return skip("Wrong message order")

    # Extract the data payload of the user prompt event.
    user = rows[i]["data"]
    # Extract the data payload of the final assistant reply event.
    reply = rows[j]["data"]

    # Copilot may represent absent optional collections as null, [], or {}.
    # Do not mistake an empty collection for an actual attachment/tool request.
    # Read optional attachments attached to the user's message.
    attachments = user.get("attachments")
    # Read optional toolRequests attached to the assistant's reply.
    requests = reply.get("toolRequests")
    # Helper returning True when an optional field is None or an empty list/dict.
    def empty_collection(value):
        # Treat None, [], and {} uniformly as "absent".
        return value is None or (isinstance(value, (list, dict)) and not value)
    # Disallow attachments in strict mode (`not latest`), and always disallow toolRequests in any mode.
    if (not latest and not empty_collection(attachments)) or not empty_collection(requests):
        # Shape-only diagnostics; never log attachment names or tool arguments.
        # Helper formatting only the type and length of a value so no sensitive content is logged.
        def shape(value):
            # Return e.g. "list(2)" or "NoneType" without inspecting elements.
            return type(value).__name__ + (f"({len(value)})" if isinstance(value, (list, dict, str)) else "")
        # Skip caching and log only the structural shapes of attachments/toolRequests.
        return skip("Attachments or tool requests: attachments=" + shape(attachments)
                    + ", toolRequests=" + shape(requests))

    # In private capture mode, note when attachment metadata was present (team sharing still blocks it).
    if latest and not empty_collection(attachments):
        # Record diagnostic notice that private capture proceeded while sharing remains restricted.
        debug("Private capture: attachment metadata present; sharing remains restricted")

    # Double-check the final reply row itself does not belong to a nested subagent or tool call.
    if rows[j].get("agentId") or reply.get("parentToolCallId"):
        # Reject nested agent replies.
        return skip("Nested agent reply")

    # Ensure every assistant reply chunk is either unphased or marked as a final response/answer (not intermediate thinking).
    if any(rows[n]["data"].get("phase") not in (None, "response", "final_answer") for n in reply_indices):
        # Avoid caching intermediate reasoning or status phases.
        return skip("Non-final reply phase")

    # Confirm completion
    # Inspect events occurring after the final assistant reply, ignoring benign hook/usage telemetry.
    tail = [
        k for k in kinds[j + 1:]
        if k not in ("hook.start", "hook.end", "assistant.usage")
    ]

    # Reject if another assistant turn already started right after this reply.
    if "assistant.turn_start" in tail:
        # Indicates the reply was not the true end of the turn.
        return skip("Another turn started")

    # Require an explicit turn-end or idle signal after the reply...
    if not any(
        k in ("assistant.turn_end", "session.idle")
        for k in tail
    ):
        # ...unless the hook explicitly reported `stop == "end_turn"` and tail only has benign shutdown/info events.
        if stop != "end_turn" or any(k not in ("session.shutdown", "session.usage_info", "assistant.usage", "session.info") for k in tail):
            # Refuse to cache if completion cannot be positively confirmed.
            return skip("Completion unconfirmed")

    # Extract the actual question and answer
    # Read the user's raw prompt text.
    prompt = user.get("content")
    # Concatenate all qualifying assistant reply chunks in order, separated by blank lines.
    answer = "\n\n".join(rows[n]["data"]["content"] for n in reply_indices)

    # Verify the prompt passes `topic()` (non-empty, no secrets) and the answer is non-empty text.
    if not topic(prompt) or not isinstance(answer, str) or not answer.strip():
        # Skip blank or secret-containing prompts/answers.
        return skip("Missing text or ineligible prompt")

    # Enforce a 100 KB size cap on answers and scan the answer for accidental secrets/API keys.
    if len(answer) > 100000 or SECRET.search(answer):
        # Never store oversized responses or answers containing secrets.
        return skip("Sensitive or oversized answer")

    # Return the validated (prompt, answer) pair ready for capture.
    return prompt, answer

# Main hook entrypoint invoked on agent stop: validates eligibility, reads the turn, binds submission,
# and publishes the completed answer to private/team server caches (or falls back to the local cache).
def capture(config, payload):
    # Import datetime locally to timestamp debug log entries without adding startup overhead when unused.
    from datetime import datetime

    # Path to the local debug log inside the AI Receipt home directory.
    log_file = HOME / "cache_debug.log"

    # Best-effort logger writing timestamped non-sensitive diagnostics to `cache_debug.log`.
    def debug(message):
        # Wrap file logging in try/except so logging errors never break the editor/CLI hook.
        try:
            # Ensure the AI Receipt home directory exists before opening the log file.
            HOME.mkdir(parents=True, exist_ok=True)
            # Append the timestamped diagnostic line in UTF-8.
            with open(log_file, "a", encoding="utf-8") as f:
                # Write one formatted log line.
                f.write(f"{datetime.now()} | {message}\n")
        # Silently ignore disk/permission errors during debug logging.
        except OSError:
            # Logging is strictly diagnostic; do not interrupt capture.
            pass

    # Record receipt of an agent-stop hook invocation.
    debug("Agent stop received")

    # Shallow-copy `payload` so normalizing camelCase aliases into snake_case does not mutate caller data.
    payload = dict(payload)

    # Mapping of canonical snake_case field names to possible camelCase hook aliases.
    fields = [
        ("session_id", "sessionId"),
        ("transcript_path", "transcriptPath"),
        ("stop_hook_active", "stopHookActive")
    ]

    # Normalize alias fields while rejecting payloads that supply conflicting values for the same field.
    for target, alias in fields:
        # Check if the camelCase alias is present in the hook payload.
        if alias in payload:
            # If both forms are present and disagree, refuse to process an ambiguous payload.
            if target in payload and payload[target] != payload[alias]:
                # Log the field conflict for diagnostics.
                debug("Conflicting hook fields")
                # Abort capture cleanly.
                return False

            # Copy the alias value under the canonical snake_case key.
            payload[target] = payload[alias]

    # Log only the field names present in the payload (never their values) for troubleshooting hook versions.
    debug(f"Available fields: {list(payload.keys())}")

    # Verify the user config and payload satisfy baseline eligibility (auth token, opt-in, no attachments/agents).
    if not eligible(config, payload):
        # Log eligibility failure.
        debug("Cache eligibility failed")
        # Stop without capturing.
        return False

    # Prevent infinite recursion if a stop hook itself triggered this callback.
    if payload.get("stop_hook_active"):
        # Log re-entrant stop hook guard.
        debug("Stop hook already active")
        # Stop without capturing.
        return False

    # Ensure a transcript path was supplied before attempting validation.
    if not payload.get("transcript_path"):
        # Log missing transcript path.
        debug("Transcript path missing")
        # Stop without capturing.
        return False

    # Validate the transcript path against allowed Copilot session directories.
    path = path_for(payload,debug)

    # Abort if path validation rejected the transcript location.
    if path is None:
        # Log path validation failure.
        debug("Transcript path validation failed")
        # Stop without capturing.
        return False

    # Confirm the transcript path passed all security and location checks.
    debug("Transcript path accepted")

    # Attempt to read and validate the latest completed turn for private capture.
    turn = read_turn(payload, debug, latest=True)
    # A Stop callback may precede a final buffered transcript write. Bounded retry.
    if not turn and payload.get('stopReason', payload.get('stop_reason')) == 'end_turn':
        # Retry twice with short backoffs (0.15s, then 0.35s) to allow Copilot to flush its transcript buffer.
        for delay in (0.15, 0.35):
            # Sleep briefly before re-reading the transcript file.
            time.sleep(delay)
            # Re-attempt reading the latest turn after the flush delay.
            turn = read_turn(payload, debug, latest=True)
            # Exit the retry loop as soon as a valid turn is read.
            if turn:
                # Valid turn obtained; proceed to publication.
                break

    # Abort if the turn remained unavailable, incomplete, or ineligible after retries.
    if not turn:
        # Log turn-level failure.
        debug("Transcript format or eligibility check failed")
        # Return False so the hook exits cleanly.
        return False

    # Unpack the validated prompt and answer strings.
    prompt, answer = turn

    # Log character lengths only (never log prompt or answer contents).
    debug(f"Prompt length: {len(prompt)}")
    # Log answer character length for diagnostics.
    debug(f"Answer length: {len(answer)}")

    # Bind the capture to the account that submitted this prompt. A stop from
    # account A must never publish to account B after reconnecting.
    if not config.get('token') or not consume_submission(config, payload, prompt):
        # Log that no matching active-account submission marker existed for this turn.
        debug('Capture skipped: no matching submission for the active device/account')
        # Refuse to publish across account/device boundaries.
        return False
    # Import server publication helpers lazily to keep module load fast when only checking eligibility/paths.
    from shared_cache import private_publish, native_publish
    # First attempt to publish the answer to the user's private server cache.
    try:
        # Upload the prompt/answer pair privately and record whether it succeeded.
        saved = private_publish(prompt, answer, config, payload)
        # Log private publication outcome.
        debug(f"Private answer automatically published: {saved}")
    # Catch network/HTTP/server errors so private publish failure can still fall back cleanly.
    except Exception as error:
        # Log only exception class and optional HTTP status code (never tokens or body).
        debug(f"Private publication error: {type(error).__name__} HTTP={getattr(error, 'code', 'n/a')}")
        # Mark private save as failed so fallback logic can evaluate.
        saved = False
    # Remember specifically whether private server publication succeeded (needed for semantic indexing).
    private_saved = saved
    # Track whether team/shared publication succeeded.
    shared = False
    # Shared publication remains separate: no cross-member disclosure without policy.
    if config.get('matching_consent') and config.get('auto_share_answers') is True and read_turn(payload, latest=False) == turn:
        # Attempt team-wide shared publication only when consent, opt-in, and strict single-turn equality all hold.
        try:
            # Publish the verified standalone answer to the team cache.
            shared = native_publish(prompt, answer, config, payload)
            # Log team publication outcome.
            debug(f"Team answer automatically published: {shared}")
            # Consider overall server save successful if either private or team publish succeeded.
            saved = saved or shared
        # Catch errors during optional team sharing without failing the overall capture.
        except Exception as error:
            # Log only exception class and HTTP status code.
            debug(f"Team publication error: {type(error).__name__} HTTP={getattr(error, 'code', 'n/a')}")
    # If the answer was saved to at least one server cache, optionally index semantic vectors and finish.
    if saved:
        # The exact answer is already stored. Indexing is additive/best-effort.
        try:
            # Lazily import `semantic_cache` to compute/upload semantic vectors.
            import semantic_cache
            # Index the prompt embedding for future fuzzy retrieval.
            indexed = semantic_cache.index(prompt, config, payload, private_saved, shared)
            # Log whether semantic indexing succeeded.
            debug(f"Semantic answer vectors indexed: {indexed}")
        # Never fail capture if optional semantic indexing throws an error.
        except Exception as error:
            # Log only the exception type name.
            debug(f"Semantic indexing error: {type(error).__name__}")
        # Report capture success to the hook caller.
        return True
    # Preserve the previous encrypted local cache only as a fallback when the
    # server is unavailable and the user enabled local caching.
    if not (config.get('cache_enabled') and config.get('auto_cache') and config.get('cache_policy_v2')):
        # Local fallback is disabled by config; exit with False.
        return False
    # Re-verify current device/user identity with `/api/me` before writing to the local cache.
    try:
        # Lazily import HTTP client helper to query the active identity endpoint.
        from client import request
        # Fetch the currently authenticated user profile from the server with a 5-second timeout.
        me = request('/api/me', config=config, timeout=5)
        # Abort if the active user ID or org ID no longer matches the loaded config.
        if me.get('id') != config['user']['id'] or me.get('org_id') != config['user'].get('org_id'):
            # Log identity mismatch.
            debug('Private capture skipped: active identity changed')
            # Refuse to store under a mismatched identity.
            return False
    # Abort local fallback if device authorization check fails or server is unreachable.
    except Exception:
        # Log authorization unavailability.
        debug('Private capture skipped: device authorisation unavailable')
        # Exit without writing to the local cache.
        return False
    # Compute the deterministic workspace/user scope hash for local storage.
    key = scope(config, payload, topic(prompt))

    # Stop if the workspace scope could not be resolved (e.g., missing/relative cwd).
    if not key:
        # Log missing scope.
        debug("Workspace scope unavailable")
        # Return False without storing.
        return False

    # Write the prompt/answer pair into the encrypted local cache.
    try:
        # Persist the entry in `local_cache` with optional local semantic flag.
        saved = remember(
            prompt,
            _CACHE_MODEL,
            answer,
            key,
            config.get("semantic", False)
        )

        # Log whether the local cache accepted the entry.
        debug(f"Answer stored: {saved}")
        # Return the boolean result of `remember(...)`.
        return saved

    # Catch any encryption/database error during local storage cleanly.
    except Exception as error:
        # Log only the exception class name.
        debug(f"Storage error: {type(error).__name__}")
        # Fail safely by returning False.
        return False


# Looks up a cached answer in the encrypted local cache for `prompt` within the current workspace scope.
# We need this helper so the prompt hook can check local fallback hits when caching v2 policies are enabled.
def find(config, payload, prompt, embedding=None):
    # Check whether the prompt is a valid standalone candidate (non-empty, no secrets).
    name = topic(prompt)
    # Enforce topic validity, payload eligibility, and all required local-cache policy flags before querying.
    if not name or not eligible(config, payload) or not config.get("cache_enabled") or not config.get("cache_policy_v2") or not config.get("auto_cache"):
        # Return empty miss tuple `(answer, metadata)` when any check fails.
        return None, None
    # Derive the scoped cache key for this user, org, URL, workspace, and topic.
    key = scope(config, payload, name)
    # Abort lookup if workspace scope could not be computed.
    if not key:
        # Return empty miss tuple.
        return None, None
    # Query `local_cache.lookup` using the prompt, cache model tag, scope key, and optional embedding.
    return lookup(prompt, _CACHE_MODEL, key, embedding)


# Computes the local marker-file path for tracking a pending prompt submission by hashed session ID.
# We need this so prompt-submit and stop hooks can correlate turns without storing raw session IDs in filenames.
def _submission_path(payload):
    # Read session ID supporting both snake_case and camelCase hook keys.
    sid = payload.get('session_id') or payload.get('sessionId')
    # Reject missing, non-string, or overly long session IDs (> 512 chars).
    if not isinstance(sid, str) or not sid or len(sid) > 512:
        # Signal caller that no valid pending-turn file path can be constructed.
        return None
    # Store marker JSON inside `<HOME>/pending_turns/<sha256(sid)>.json`.
    return HOME / 'pending_turns' / (fingerprint(sid) + '.json')


# Computes a cryptographic digest binding the server URL, auth token, org ID, and user ID.
# We need this so a stop hook running after an account switch cannot publish an earlier user's turn.
def _binding(config):
    # Safely extract user metadata dict (defaulting to empty dict if absent).
    user = config.get('user') or {}
    # Hash the full account/device identity tuple into an opaque SHA-256 fingerprint.
    return fingerprint([config.get('url'), config.get('token'), user.get('org_id'), user.get('id')])


# Records an opaque pending-turn marker when a user submits an eligible prompt.
# We need this so the subsequent stop hook can verify the prompt belonged to the active account and wasn't tampered with.
def remember_submission(config, payload, prompt):
    """Store only digests, never actual prompt text or credentials."""
    # Derive the marker file path for this session.
    path = _submission_path(payload)
    # Require both a valid session path and an active authentication token.
    if path is None or not config.get('token'):
        # Cannot record a binding without a session and token.
        return False
    # Perform directory cleanup and atomic marker write safely.
    try:
        # If the turn is ineligible or contains secrets, delete any stale marker and decline recording.
        if not eligible(config, payload) or not topic(prompt):
            # Remove any leftover marker for this session so stale state cannot linger.
            path.unlink(missing_ok=True)
            # Signal that no pending submission was recorded.
            return False
        # Create `pending_turns` directory with owner-only permissions (0700) if it does not yet exist.
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Capture current Unix timestamp for TTL expiry checks and marker creation time.
        now = time.time()
        # Remove expired markers; the directory is dedicated to AI Receipt.
        for old in path.parent.glob('*.json'):
            # Wrap per-file cleanup so one locked/missing file does not stop cleaning others.
            try:
                # Delete marker files older than 24 hours (86,400 seconds).
                if now - old.stat().st_mtime > 86400:
                    # Unlink expired marker file if still present.
                    old.unlink(missing_ok=True)
            # Ignore transient filesystem errors during opportunistic cleanup.
            except OSError:
                # Continue cleaning remaining files.
                pass
        # Create a unique temporary file in the same directory so `os.replace` is atomic on the same filesystem.
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='turn-')
        # Write the JSON digests to the temp file and atomically swap it into `path`.
        try:
            # Wrap the raw file descriptor as a UTF-8 text file and automatically close it on exit.
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                # Persist only hashed account binding, hashed prompt, and creation timestamp.
                json.dump({'binding': _binding(config), 'prompt': fingerprint(prompt), 'created': now}, f)
            # Atomically replace the target marker file with the fully written temp file.
            os.replace(tmp, path)
        # Ensure any leftover temp file is cleaned up if writing or replacing failed.
        finally:
            # Remove `tmp` if it still exists (e.g., if an exception happened before `os.replace`).
            if os.path.exists(tmp): os.unlink(tmp)
        # Confirm the submission marker was successfully persisted.
        return True
    # Fail closed if disk permissions or I/O errors prevent writing the marker.
    except OSError:
        # Return False so capture will not assume a missing marker succeeded.
        return False


# Deletes the pending submission marker for the session in `payload`, if one exists.
# We need this to clean up after a turn is consumed, aborted, or cancelled.
def discard_submission(payload):
    # Compute the marker file path for this session.
    path = _submission_path(payload)
    # Only attempt deletion if a valid session path was resolved.
    if path is not None:
        # Remove the marker file if present, ignoring missing-file or permission errors.
        try: path.unlink(missing_ok=True)
        # Ignore OSError so cleanup never crashes a hook.
        except OSError: pass


# Verifies and consumes (single-use) the pending submission marker matching `config`, `payload`, and `prompt`.
# We need single-use consumption so a captured turn cannot be replayed or published after an account change.
def consume_submission(config, payload, prompt):
    # Lazily import `load` to fetch the latest on-disk config and verify the device pairing hasn't changed.
    from client import load
    # Lazily import `same_pairing` to compare the passed `config` with the current on-disk `config`.
    from shared_cache import same_pairing
    # Resolve the marker file path for this session.
    path = _submission_path(payload)
    # Reject immediately if the payload lacks a valid session ID.
    if path is None:
        # No marker can exist without a valid session path.
        return False
    # Read and validate the marker contents, always deleting the marker afterward in `finally`.
    try:
        # Parse the stored marker JSON from disk.
        data = json.loads(path.read_text(encoding='utf-8'))
        # Load the current live config to detect account/token changes since the prompt was submitted.
        current = load()
        # Require: same pairing on disk, current config eligible, matching account binding, matching prompt hash, and age within 24h.
        return (same_pairing(config, current) and eligible(current, payload)
                and data.get('binding') == _binding(config)
                and data.get('prompt') == fingerprint(prompt)
                and 0 <= time.time() - float(data['created']) <= 86400)
    # Fail closed if the marker is missing, corrupted, or missing expected fields.
    except (OSError, ValueError, KeyError, TypeError):
        # Reject capture when verification fails.
        return False
    # Always delete the marker once checked so each submission can only authorize one capture.
    finally:
        # Remove the consumed or invalid marker file.
        discard_submission(payload)


# Flags the pending submission marker when the user explicitly declines a cached answer suggestion.
# We need this so the downstream prompt-transform hook respects the rejection and sends the prompt to the LLM instead.
def mark_reuse_rejected(config, payload, prompt):
    """Tell the subsequent transform hook not to rewrite a rejected exact hit."""
    # Resolve the marker file path for this session.
    path = _submission_path(payload)
    # Return early if no valid session ID is present.
    if path is None: return
    # Attempt to read, verify, and update the marker with `reuse_rejected = True`.
    try:
        # Load the existing submission marker JSON.
        data = json.loads(path.read_text(encoding='utf-8'))
        # Only update the marker if it belongs to the same account binding and exact prompt hash.
        if data.get('binding') == _binding(config) and data.get('prompt') == fingerprint(prompt):
            # Record that the user rejected reusing the cached hit for this prompt.
            data['reuse_rejected'] = True
            # Write the updated marker JSON back to disk.
            path.write_text(json.dumps(data), encoding='utf-8')
    # Ignore missing or unreadable markers silently since rejection tracking is best-effort.
    except (OSError, ValueError):
        # No action needed if the marker cannot be updated.
        pass

# Checks whether the user previously rejected a cached answer for this active session, account, and prompt.
# We need this in the transform hook to avoid forcing a rejected cached reply back onto the user.
def reuse_rejected(config, payload, prompt):
    # Resolve the marker file path for this session.
    path = _submission_path(payload)
    # Return False immediately if no valid session path exists.
    if path is None: return False
    # Read and validate the rejection flag and confirm the marker still matches and hasn't expired.
    try:
        # Parse the stored submission marker JSON.
        data = json.loads(path.read_text(encoding='utf-8'))
        # Return True only if `reuse_rejected` is set, binding/prompt hashes match, and marker age is within 24 hours.
        return bool(data.get('reuse_rejected') and data.get('binding') == _binding(config)
                    and data.get('prompt') == fingerprint(prompt) and 0 <= time.time()-float(data['created']) <= 86400)
    # Fail safe to False if the marker does not exist or cannot be parsed.
    except (OSError, ValueError, KeyError, TypeError):
        # Treat unreadable or expired markers as not rejected.
        return False

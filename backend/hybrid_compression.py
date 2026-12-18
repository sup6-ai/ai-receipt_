# Module-level docstring and Caveman CLI compression adapter: wraps the pinned local binary to propose verified lossless reductions without conversational rewriting or inference calls.
"""Adapter for the pinned Caveman CLI, not a second compression engine.

Native auto detection is used for all eligible content. A candidate is only
returned when a local verifier can establish that no unique data was omitted.
Caveman's repetition compressor is explicit-only upstream; for native-detected
log/terminal data we may try it if the automatic result cannot be verified.
No conversational rewriting, persistent recovery service or inference model.
"""
# Import json to parse Caveman stderr reports and validate JSON payloads.
import json
# Import os to read environment configuration, check binary permissions, and inspect /dev/shm.
import os
# Import Path for OS-independent filesystem path construction and checks.
from pathlib import Path
# Import re to compile patterns for Markdown fenced blocks, repetition markers, and JSON whitespace.
import re
# Import subprocess to invoke the Caveman binary securely with timeouts and captured streams.
import subprocess
# Import tempfile to isolate per-invocation Caveman state in a disposable scratch directory.
import tempfile
# Import threading to bound concurrent Caveman subprocess executions via a semaphore.
import threading
# Import time for monotonic deadline tracking across multi-step CLI calls.
import time
# Import token_estimate to verify that candidate outputs actually reduce estimated token count.
from analysis_rules import token_estimate
# Import safe_routing_text to reject empty or sensitive inputs before invoking external compression.
from privacy import safe_routing_text

# Resolve the compression installation root from COMPRESSION_DIR, defaulting to /compression.
ROOT = Path(os.environ.get('COMPRESSION_DIR', '/compression'))
# Locate the pinned Caveman CLI executable inside the configured compression root.
BINARY = ROOT / 'caveman-engine'
# These describe the upstream wire format and Markdown block boundaries,
# not a list of keywords with which to classify a user's prompt.
# Match backtick/tilde Markdown code fences so prose outside fenced blocks stays untouched.
FENCE = re.compile(r'(?m)^([ \t]*(`{3,}|~{3,})([^\r\n]*)\r?\n)([\s\S]*?)(^[ \t]*\2[ \t]*(?=\r?$))')
# Match Caveman's exact repetition-elision marker line and capture the elided line count.
MARKER = re.compile(r'… caveman: ([1-9][0-9]*) identical lines elided …\r?')
# Match either quoted JSON string literals (kept intact) or insignificant JSON whitespace (stripped).
JSON_WHITESPACE = re.compile(r'"(?:\\.|[^"\\])*"|[ \t\r\n]+')
# Safety policy for the explicitly invoked upstream run-length compressor:
# do not elide repeated prose or code. Native Caveman classifies the data.
# Restrict explicit repetition compression strictly to native-classified log and terminal content.
REPETITION_DATA_TYPES = frozenset(('log', 'terminal'))


# Why we need it: Operational limits like timeouts, concurrency, and character caps must be configurable via environment variables while staying within safe bounds.
# What it does: Reads an environment variable, casts it to the target type, validates inclusive bounds, and raises ValueError if out of range.
def _setting(name, default, cast, low, high):
    # Read the named env var (falling back to stringified default) and convert it using `cast`.
    value = cast(os.getenv(name, str(default)))
    # Reject values outside the safe `[low, high]` range so misconfiguration cannot hang hooks or exhaust memory.
    if not low <= value <= high:
        # Fail fast at initialization with a clear range error for the operator.
        raise ValueError(f'{name} must be between {low} and {high}')
    # Return the validated configuration value.
    return value


# Why we need it: Compression proposals should only be accepted when they actually produce non-empty text with fewer estimated tokens.
# What it does: Checks that `candidate` is a non-blank string whose `token_estimate` is strictly smaller than `original`.
def smaller(original, candidate):
    # Verify string type, non-whitespace content, and strict reduction in estimated tokens.
    return isinstance(candidate, str) and bool(candidate.strip()) and token_estimate(candidate) < token_estimate(original)


# Why we need it: Structural JSON verification only applies to valid JSON objects or arrays, not arbitrary prose or primitive literals.
# What it does: Attempts to parse `text` as JSON and returns True only if the root value is a dict or list.
def json_document(text):
    # Guard JSON parsing because arbitrary prompt text frequently contains malformed or non-JSON input.
    try:
        # Parse `text` and accept only structured JSON containers (object or array).
        return isinstance(json.loads(text), (dict, list))
    # Treat syntax errors, invalid input types, and deeply nested recursion errors as non-JSON documents.
    except (ValueError, TypeError, RecursionError):
        # Signal that `text` is not a valid structured JSON document.
        return False


# Why we need it: Standard `json.dumps` normalizes escapes, numbers, and duplicate keys; we need a canonical byte-level comparison of JSON tokens without whitespace.
# What it does: Strips insignificant JSON whitespace outside quoted string literals while preserving all lexemes verbatim.
def json_form(text):
    # Preserve exact JSON lexemes except insignificant whitespace, including
    # duplicate keys, numeric precision, string escapes and member order.
    # Keep quoted string tokens intact (preserving whitespace inside strings) and drop unquoted whitespace runs.
    return JSON_WHITESPACE.sub(lambda m: m.group() if m.group().startswith('"') else '', text)


# Why we need it: Upstream repetition compression must be verified locally to guarantee lossless reconstruction without allocating an expanded copy in memory.
# What it does: Walks `original` and `candidate` line-by-line, checks every elision marker against exact repeated lines in `original`, and returns the elided runs or None on mismatch.
def repetition_runs(original, candidate):
    """Verify exact reconstruction; return original elided runs or None.

    Only interpret official count markers. Bounds use the actual input, not
    an arbitrary repeat-count ceiling, and no expanded copy is allocated.
    """
    # Split the original text on `\n` so lines can be indexed sequentially without copying chunks repeatedly.
    source = original.split('\n')
    # Track the current verification cursor in `source`.
    index = 0
    # Remember the immediately preceding unelided line that an elision marker claims is repeated.
    previous = None
    # Collect the original text segments corresponding to each verified elision run.
    runs = []
    # Disallow compression if `original` already contains a literal Caveman marker line, avoiding ambiguity.
    if any(MARKER.fullmatch(line) for line in source):
        # Abort verification because marker collision makes exact provenance ambiguous.
        return None
    # Compare each line in the compressed candidate against the expected `source` lines.
    for line in candidate.split('\n'):
        # Check whether the current candidate line is an official Caveman elision marker.
        marker = MARKER.fullmatch(line)
        # Branch between verifying an elided run marker and verifying a literal kept line.
        if marker:
            # Reject impossible counts before converting them to integers.
            if len(marker.group(1)) > len(str(len(source))):
                # Guard against oversized integer parsing on malicious or corrupted counts.
                return None
            # Parse the declared count of omitted identical lines.
            count = int(marker.group(1))
            # Require a preceding non-blank line and ensure the claimed `count` fits within remaining `source` lines.
            if previous is None or not previous.strip() or index + count > len(source):
                # Reject invalid or out-of-bounds elision markers.
                return None
            # Confirm every single omitted line in `source[index:index + count]` matches `previous` verbatim.
            if any(source[i] != previous for i in range(index, index + count)):
                # Fail verification immediately if any omitted line differs.
                return None
            # Retain the original lines to ask Caveman itself whether the
            # collapsed material is log/terminal data, rather than prose.
            # Slice the full repeated run (including the anchor line at `index - 1`) for type re-checking.
            runs.append('\n'.join(source[index-1:index+count]) + '\n')
            # Advance the `source` cursor past all verified identical lines.
            index += count
            # Reset `previous` so consecutive elision markers cannot chain without an anchor line.
            previous = None
        # Handle normal (non-marker) candidate lines that must match `source` verbatim.
        else:
            # Fail if candidate has trailing lines past `source` or the line content differs from `source[index]`.
            if index >= len(source) or source[index] != line:
                # Reject any modification to non-marker lines.
                return None
            # Advance past the matched line in `source`.
            index += 1
            # Record this line as a potential anchor for a subsequent elision marker.
            previous = line
    # Succeed only if at least one run was elided and every line of `source` was accounted for.
    return runs if runs and index == len(source) else None


# Why we need it: Callers or tests that only need a boolean check on repetition preservation shouldn't have to inspect the returned run list.
# What it does: Returns True if `repetition_runs` verifies exact lossless reconstruction for `candidate`, else False.
def repetitions_preserved(original, candidate):
    # Delegate to `repetition_runs` and convert a non-None run list into a boolean verdict.
    return repetition_runs(original, candidate) is not None


# Why we need it: Encapsulates Caveman CLI configuration, concurrency limits, subprocess isolation, and multi-stage verification behind a stateful compressor service.
# What it does: Manages settings, executes bounded Caveman CLI invocations in ephemeral scratch directories, and returns verified compression proposals.
class CavemanCompressor:
    # Why we need it: Initializes runtime budgets, input size caps, and concurrency throttling from environment settings once at startup.
    # What it does: Populates timeout, concurrency, and max_chars attributes and creates a BoundedSemaphore to cap parallel subprocesses.
    def __init__(self):
        # Operational defaults, configurable by the deployment owner. The
        # upper timeout bound stays inside the source hook's HTTP budget.
        # Configure per-request wall-clock budget in seconds (0.1s to 8s).
        self.timeout = _setting('COMPRESSION_TIMEOUT_SECONDS', 5, float, 0.1, 8)
        # Configure maximum simultaneous Caveman subprocess invocations (1 to 64).
        self.concurrency = _setting('COMPRESSION_CONCURRENCY', 2, int, 1, 64)
        # Configure maximum input character length accepted for compression (1 to 16 MiB chars).
        self.max_chars = _setting('COMPRESSION_MAX_CHARS', 100000, int, 1, 16_777_216)
        # Enforce the concurrency limit with a bounded semaphore so release mismatches are caught.
        self.slots = threading.BoundedSemaphore(self.concurrency)

    # Why we need it: Health endpoints and smoke tests need to inspect whether the Caveman binary is executable and what runtime limits are active.
    # What it does: Returns a status dict reporting engine name, binary availability, and configured resource limits.
    def status(self):
        # Assemble current binary executability check alongside configured timeout, concurrency, and max character limits.
        return {'engine': 'caveman', 'caveman_installed': BINARY.is_file() and os.access(BINARY, os.X_OK),
                'timeout_seconds': self.timeout, 'concurrency': self.concurrency, 'max_chars': self.max_chars}

    # Why we need it: Running an external CLI safely requires strict deadline enforcement, isolated temporary state, and a minimal sanitized environment.
    # What it does: Checks remaining time against `deadline`, creates a disposable scratch directory (preferring `/dev/shm`), and runs `BINARY` with `args` and `text` on stdin.
    def _invoke(self, args, text, deadline):
        # Compute remaining seconds before the request-wide deadline expires.
        remaining = deadline - time.monotonic()
        # Abort before spawning a subprocess if the deadline has already elapsed.
        if remaining <= 0:
            # Raise TimeoutExpired so callers handle pre-spawn expiration identically to subprocess timeouts.
            raise subprocess.TimeoutExpired(args, self.timeout)
        # Isolate any upstream recovery files per operation. No recovery
        # handle leaves this temporary directory or is sent to an AI tool.
        # /dev/shm is used on Linux when available to avoid normal disk writes.
        # Probe Linux shared-memory tmpfs to avoid writing prompt payloads to persistent disk when available.
        ram = Path('/dev/shm')
        # Use `/dev/shm` if it exists and is writable; otherwise let `tempfile` pick the OS temp directory.
        directory = str(ram) if ram.is_dir() and os.access(ram, os.W_OK) else None
        # Create an isolated per-invocation directory that is cleaned up automatically when the subprocess finishes.
        with tempfile.TemporaryDirectory(prefix='ar-cave-', dir=directory) as scratch:
            # Build a minimal environment pointing all home, cache, temp, and Caveman DB paths into `scratch`.
            env = {'PATH': '/usr/bin:/bin', 'HOME': scratch, 'XDG_DATA_HOME': scratch,
                   'XDG_CACHE_HOME': scratch, 'CAVEMAN_HOME': scratch, 'TMPDIR': scratch,
                   'CAVEMAN_CCR_DB': str(Path(scratch) / 'ccr.db')}
            # Execute the pinned binary directly (no shell), piping UTF-8 `text` to stdin and enforcing `remaining` timeout.
            return subprocess.run([str(BINARY), *args], input=text.encode('utf-8'),
                                  capture_output=True, cwd=scratch, env=env,
                                  timeout=remaining, check=True)

    # Why we need it: Verification of elided runs requires asking Caveman to classify each extracted run independently.
    # What it does: Invokes `caveman-engine detect` on `text` within `deadline` and returns the trimmed content-type label.
    def _detect(self, text, deadline):
        # Run Caveman's `detect` subcommand against `text`.
        p = self._invoke(['detect'], text, deadline)
        # Decode stdout as UTF-8 and strip surrounding whitespace to get the detected type name.
        return p.stdout.decode('utf-8').strip()

    # Why we need it: Compressing text via the CLI requires validating the structured JSON metadata report emitted on stderr before accepting stdout.
    # What it does: Invokes `compress` (optionally with `--type kind`), validates stderr report fields and token counts, and returns `(result_text, detected_type)`.
    def _run(self, text, deadline, kind=None):
        # Omit `--type` for native auto-detection or pass `--type <kind>` when explicitly invoking a compressor.
        args = ['compress'] if kind is None else ['compress', '--type', kind]
        # Execute the Caveman compression command within the remaining deadline.
        p = self._invoke(args, text, deadline)
        # Decode the compressed candidate text from stdout.
        candidate = p.stdout.decode('utf-8')
        # Parse the structured diagnostics report from stderr.
        report = json.loads(p.stderr)
        # Reject non-dict reports or any report indicating an upstream error.
        if not isinstance(report, dict) or report.get('error'):
            # Raise ValueError so the caller treats malformed/failed reports as an engine error.
            raise ValueError('Caveman returned an invalid or failed report')
        # Extract the content type classification reported by Caveman.
        detected = report.get('content_type')
        # Ensure `detected` is a non-empty string and matches `kind` whenever an explicit type was requested.
        if not isinstance(detected, str) or not detected or (kind is not None and detected != kind):
            # Reject mismatched or missing content types from upstream.
            raise ValueError('Caveman content type mismatch')
        # Read reported token counts before and after compression for sanity checks.
        before, after = report.get('tokens_before'), report.get('tokens_after')
        # Enforce strict `int` types (excluding bool) and non-negative monotonic token counts (`0 <= after <= before`).
        if type(before) is not int or type(after) is not int or not 0 <= after <= before:
            # Reject corrupted or nonsensical token count telemetry.
            raise ValueError('Caveman returned invalid token counts')
        # Fall back to original `text` if Caveman reported zero savings or local `smaller()` check disagrees.
        if before == after or not smaller(text, candidate):
            # Return unchanged `text` paired with `detected` so callers can still inspect the native classification.
            return text, detected
        # Return the smaller candidate along with its detected content type.
        return candidate, detected

    # Why we need it: Upstream compression outputs must be independently proved lossless before being surfaced to users or AI tools.
    # What it does: Verifies either exact JSON token-stream equivalence or lossless log/terminal repetition elision with per-run type confirmation.
    def _verified(self, text, candidate, detected, deadline):
        # Reject no-op outputs immediately since they offer no compression benefit.
        if candidate == text:
            # Indicate nothing changed so callers can try a fallback or return `no_safe_reduction`.
            return False
        # Do not trust a compressed byte count, a recovery handle, or the
        # upstream lossless flag alone. Verify the result independently.
        # For JSON documents, verify `candidate` still parses as JSON and matches `text` lexeme-for-lexeme ignoring whitespace.
        if json_document(text):
            # Require both structural validity and identical whitespace-stripped JSON lexemes.
            return json_document(candidate) and json_form(text) == json_form(candidate)
        # Reject any non-JSON compression unless native/explicit type is an allowed repetition-eligible type.
        if detected not in REPETITION_DATA_TYPES and detected != 'repetition':
            # Refuse unverified prose/code rewrites to protect semantic fidelity.
            return False
        # Verify line-by-line reconstruction of all elided repetition runs in `candidate`.
        runs = repetition_runs(text, candidate)
        # Reject the candidate if reconstruction failed or no official elision markers were verified.
        if runs is None:
            # Signal verification failure.
            return False
        # Native detection is heuristic, not semantic proof. Confirm each
        # omitted run is native-detected data and still require user review.
        # Re-classify every distinct elided run with `detect` to ensure none of the elided content looks like prose or code.
        return all(self._detect(run, deadline) in REPETITION_DATA_TYPES for run in set(runs))

    # Why we need it: Coordinates native auto-compression, optional fence-label consistency checks, and the explicit repetition fallback for log/terminal blocks.
    # What it does: Runs Caveman auto-detection on `text`, honors `declared_type` mismatches, verifies the candidate, and retries with `--type repetition` when appropriate.
    def _process(self, text, deadline, declared_type=None):
        # No --type on the first invocation: upstream owns classification.
        # First pass: ask Caveman to classify and compress `text` automatically.
        candidate, detected = self._run(text, deadline)
        # An explicit fence label is user-supplied information. Do not treat a
        # labeled source-code example as logs just because its contents happen
        # to look like logs. Unlabeled blocks use native detection alone.
        # Abort compression on fenced blocks when the user's fence tag disagrees with Caveman's detected type.
        if declared_type and declared_type != detected:
            # Preserve the original block unchanged to respect explicit user labeling.
            return text
        # Return the auto-compressed candidate immediately if local lossless verification succeeds.
        if self._verified(text, candidate, detected, deadline):
            # Accept the verified candidate for this block.
            return candidate
        # If native detection classified the input as log/terminal data, retry using Caveman's explicit repetition compressor.
        if detected in REPETITION_DATA_TYPES:
            # Repetition is explicitly opt-in in the upstream registry. The
            # native-detected data type is the only dispatch signal here.
            # Invoke Caveman explicitly with `--type repetition`.
            candidate, kind = self._run(text, deadline, 'repetition')
            # Accept the repetition-compressed candidate only if it passes full local verification.
            if self._verified(text, candidate, kind, deadline):
                # Return the verified repetition-compressed text.
                return candidate
        # Fall back to the original `text` when no verified lossless reduction was achieved.
        return text

    # Why we need it: Public entry point used by hooks and smoke tests to safely compress prompts while protecting surrounding instructions and enforcing resource budgets.
    # What it does: Validates routing safety, size, binary availability, and semaphore slots; compresses either fenced blocks or full text; and returns a structured result dict.
    def compress(self, text):
        # Why we need it: Multiple early-exit and error branches return the unmodified input with a specific status reason.
        # What it does: Builds the standard uncompressed response dictionary carrying the original `text` and given `status`.
        def original(status):
            # Return the unmodified proposal, empty engine list, and diagnostic status string.
            return {'proposal': text, 'engines': [], 'status': status}
        # Reject empty or sensitive inputs before touching external binaries.
        if not safe_routing_text(text):
            # Return immediately with `sensitive_or_empty` status.
            return original('sensitive_or_empty')
        # Enforce the configured maximum character length to bound latency and memory.
        if len(text) > self.max_chars:
            # Return immediately with `resource_limit` status.
            return original('resource_limit')
        # Verify the Caveman binary is present and executable before acquiring a concurrency slot.
        if not self.status()['caveman_installed']:
            # Return immediately with `unavailable` status.
            return original('unavailable')
        # Try to acquire a concurrency slot without blocking so requests never pile up behind slow calls.
        if not self.slots.acquire(blocking=False):
            # Return immediately with `busy` status when all concurrency slots are occupied.
            return original('busy')
        # Ensure the acquired semaphore slot is always released regardless of success, timeout, or error.
        try:
            # Establish a single shared monotonic deadline across all subprocess calls in this request.
            deadline = time.monotonic() + self.timeout
            # Preserve instruction text outside fenced data. No fence-tag
            # allowlist: Caveman classifies each complete fenced body itself.
            # Find all Markdown code/data fences so surrounding prompt prose is never altered.
            blocks = list(FENCE.finditer(text))
            # Compress each fenced block independently if any fences exist; otherwise process the full prompt.
            if blocks:
                # Accumulate output slices and track the end offset of the previous matched block.
                out, end = [], 0
                # Iterate over each matched Markdown fence in order.
                for match in blocks:
                    # Append any prose/instructions between the previous fence and this fence verbatim.
                    out.append(text[end:match.start()])
                    # Unpack opening fence line, fence delimiter, info-string label, body, and closing fence line.
                    header, _, label, body, closing = match.groups()
                    # Extract whitespace-delimited tokens from the normalized fence info string.
                    declared = label.strip().lower().split()
                    # Compress only the fenced body, passing the first fence language/type token if present.
                    changed = self._process(body, deadline, declared[0] if declared else None)
                    # Restore trailing newline on modified bodies when the original body ended with a newline (preserving CRLF vs LF).
                    if changed != body and body.endswith('\n') and not changed.endswith('\n'):
                        # Append `\r\n` if original used CRLF, otherwise `\n`.
                        changed += '\r\n' if body.endswith('\r\n') else '\n'
                    # Reassemble the opening fence header, processed body, and closing fence delimiter.
                    out.extend((header, changed, closing))
                    # Advance the slice cursor past the end of the current fence.
                    end = match.end()
                # Append any trailing prose after the final fenced block verbatim.
                out.append(text[end:])
                # Join all preserved prose segments and processed fenced blocks into the candidate string.
                candidate = ''.join(out)
            # Process un-fenced inputs as a single unit (logs, JSON, or prose).
            else:
                # Run `_process` on the full text without a declared fence type.
                candidate = self._process(text, deadline)
            # Confirm the final assembled candidate actually reduces estimated tokens relative to the full original text.
            if not smaller(text, candidate):
                # Report `no_safe_reduction` if verification failed or token savings were negligible.
                return original('no_safe_reduction')
            # Return the verified compressed proposal attributed to the `caveman` engine.
            return {'proposal': candidate, 'engines': ['caveman'], 'status': 'candidate'}
        # Map subprocess or pre-spawn deadline expiration to a `timeout` status without crashing the caller.
        except subprocess.TimeoutExpired:
            # Return original input tagged with `timeout`.
            return original('timeout')
        # Map I/O, JSON/report validation, recursion, or subprocess execution failures to `engine_error`.
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            # Return original input tagged with `engine_error`.
            return original('engine_error')
        # Always release the concurrency slot even if an exception occurred inside the `try` block.
        finally:
            # Release one permit back to the bounded semaphore.
            self.slots.release()


# Instantiate a shared module-level CavemanCompressor singleton for hooks, API routes, and smoke tests.
compressor = CavemanCompressor()

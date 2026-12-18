"""Adapter for the pinned Caveman CLI, not a second compression engine.

Native auto detection is used for all eligible content. A candidate is only
returned when a local verifier can establish that no unique data was omitted.
Caveman's repetition compressor is explicit-only upstream; for native-detected
log/terminal data we may try it if the automatic result cannot be verified.
No conversational rewriting, persistent recovery service or inference model.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from analysis_rules import token_estimate
from privacy import safe_routing_text

ROOT = Path(os.environ.get('COMPRESSION_DIR', '/compression'))
BINARY = ROOT / 'caveman-engine'
# These describe the upstream wire format and Markdown block boundaries,
# not a list of keywords with which to classify a user's prompt.
FENCE = re.compile(r'(?m)^([ \t]*(`{3,}|~{3,})([^\r\n]*)\r?\n)([\s\S]*?)(^[ \t]*\2[ \t]*(?=\r?$))')
MARKER = re.compile(r'… caveman: ([1-9][0-9]*) identical lines elided …\r?')
JSON_WHITESPACE = re.compile(r'"(?:\\.|[^"\\])*"|[ \t\r\n]+')
# Safety policy for the explicitly invoked upstream run-length compressor:
# do not elide repeated prose or code. Native Caveman classifies the data.
REPETITION_DATA_TYPES = frozenset(('log', 'terminal'))


def _setting(name, default, cast, low, high):
    value = cast(os.getenv(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f'{name} must be between {low} and {high}')
    return value


def smaller(original, candidate):
    return isinstance(candidate, str) and bool(candidate.strip()) and token_estimate(candidate) < token_estimate(original)


def json_document(text):
    try:
        return isinstance(json.loads(text), (dict, list))
    except (ValueError, TypeError, RecursionError):
        return False


def json_form(text):
    # Preserve exact JSON lexemes except insignificant whitespace, including
    # duplicate keys, numeric precision, string escapes and member order.
    return JSON_WHITESPACE.sub(lambda m: m.group() if m.group().startswith('"') else '', text)


def repetition_runs(original, candidate):
    """Verify exact reconstruction; return original elided runs or None.

    Only interpret official count markers. Bounds use the actual input, not
    an arbitrary repeat-count ceiling, and no expanded copy is allocated.
    """
    source = original.split('\n')
    index = 0
    previous = None
    runs = []
    if any(MARKER.fullmatch(line) for line in source):
        return None
    for line in candidate.split('\n'):
        marker = MARKER.fullmatch(line)
        if marker:
            # Reject impossible counts before converting them to integers.
            if len(marker.group(1)) > len(str(len(source))):
                return None
            count = int(marker.group(1))
            if previous is None or not previous.strip() or index + count > len(source):
                return None
            if any(source[i] != previous for i in range(index, index + count)):
                return None
            # Retain the original lines to ask Caveman itself whether the
            # collapsed material is log/terminal data, rather than prose.
            runs.append('\n'.join(source[index-1:index+count]) + '\n')
            index += count
            previous = None
        else:
            if index >= len(source) or source[index] != line:
                return None
            index += 1
            previous = line
    return runs if runs and index == len(source) else None


def repetitions_preserved(original, candidate):
    return repetition_runs(original, candidate) is not None


class CavemanCompressor:
    def __init__(self):
        # Operational defaults, configurable by the deployment owner. The
        # upper timeout bound stays inside the source hook's HTTP budget.
        self.timeout = _setting('COMPRESSION_TIMEOUT_SECONDS', 5, float, 0.1, 8)
        self.concurrency = _setting('COMPRESSION_CONCURRENCY', 2, int, 1, 64)
        self.max_chars = _setting('COMPRESSION_MAX_CHARS', 100000, int, 1, 16_777_216)
        self.slots = threading.BoundedSemaphore(self.concurrency)

    def status(self):
        return {'engine': 'caveman', 'caveman_installed': BINARY.is_file() and os.access(BINARY, os.X_OK),
                'timeout_seconds': self.timeout, 'concurrency': self.concurrency, 'max_chars': self.max_chars}

    def _invoke(self, args, text, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(args, self.timeout)
        # Isolate any upstream recovery files per operation. No recovery
        # handle leaves this temporary directory or is sent to an AI tool.
        # /dev/shm is used on Linux when available to avoid normal disk writes.
        ram = Path('/dev/shm')
        directory = str(ram) if ram.is_dir() and os.access(ram, os.W_OK) else None
        with tempfile.TemporaryDirectory(prefix='ar-cave-', dir=directory) as scratch:
            env = {'PATH': '/usr/bin:/bin', 'HOME': scratch, 'XDG_DATA_HOME': scratch,
                   'XDG_CACHE_HOME': scratch, 'CAVEMAN_HOME': scratch, 'TMPDIR': scratch,
                   'CAVEMAN_CCR_DB': str(Path(scratch) / 'ccr.db')}
            return subprocess.run([str(BINARY), *args], input=text.encode('utf-8'),
                                  capture_output=True, cwd=scratch, env=env,
                                  timeout=remaining, check=True)

    def _detect(self, text, deadline):
        p = self._invoke(['detect'], text, deadline)
        return p.stdout.decode('utf-8').strip()

    def _run(self, text, deadline, kind=None):
        args = ['compress'] if kind is None else ['compress', '--type', kind]
        p = self._invoke(args, text, deadline)
        candidate = p.stdout.decode('utf-8')
        report = json.loads(p.stderr)
        if not isinstance(report, dict) or report.get('error'):
            raise ValueError('Caveman returned an invalid or failed report')
        detected = report.get('content_type')
        if not isinstance(detected, str) or not detected or (kind is not None and detected != kind):
            raise ValueError('Caveman content type mismatch')
        before, after = report.get('tokens_before'), report.get('tokens_after')
        if type(before) is not int or type(after) is not int or not 0 <= after <= before:
            raise ValueError('Caveman returned invalid token counts')
        if before == after or not smaller(text, candidate):
            return text, detected
        return candidate, detected

    def _verified(self, text, candidate, detected, deadline):
        if candidate == text:
            return False
        # Do not trust a compressed byte count, a recovery handle, or the
        # upstream lossless flag alone. Verify the result independently.
        if json_document(text):
            return json_document(candidate) and json_form(text) == json_form(candidate)
        if detected not in REPETITION_DATA_TYPES and detected != 'repetition':
            return False
        runs = repetition_runs(text, candidate)
        if runs is None:
            return False
        # Native detection is heuristic, not semantic proof. Confirm each
        # omitted run is native-detected data and still require user review.
        return all(self._detect(run, deadline) in REPETITION_DATA_TYPES for run in set(runs))

    def _process(self, text, deadline, declared_type=None):
        # No --type on the first invocation: upstream owns classification.
        candidate, detected = self._run(text, deadline)
        # An explicit fence label is user-supplied information. Do not treat a
        # labeled source-code example as logs just because its contents happen
        # to look like logs. Unlabeled blocks use native detection alone.
        if declared_type and declared_type != detected:
            return text
        if self._verified(text, candidate, detected, deadline):
            return candidate
        if detected in REPETITION_DATA_TYPES:
            # Repetition is explicitly opt-in in the upstream registry. The
            # native-detected data type is the only dispatch signal here.
            candidate, kind = self._run(text, deadline, 'repetition')
            if self._verified(text, candidate, kind, deadline):
                return candidate
        return text

    def compress(self, text):
        def original(status):
            return {'proposal': text, 'engines': [], 'status': status}
        if not safe_routing_text(text):
            return original('sensitive_or_empty')
        if len(text) > self.max_chars:
            return original('resource_limit')
        if not self.status()['caveman_installed']:
            return original('unavailable')
        if not self.slots.acquire(blocking=False):
            return original('busy')
        try:
            deadline = time.monotonic() + self.timeout
            # Preserve instruction text outside fenced data. No fence-tag
            # allowlist: Caveman classifies each complete fenced body itself.
            blocks = list(FENCE.finditer(text))
            if blocks:
                out, end = [], 0
                for match in blocks:
                    out.append(text[end:match.start()])
                    header, _, label, body, closing = match.groups()
                    declared = label.strip().lower().split()
                    changed = self._process(body, deadline, declared[0] if declared else None)
                    if changed != body and body.endswith('\n') and not changed.endswith('\n'):
                        changed += '\r\n' if body.endswith('\r\n') else '\n'
                    out.extend((header, changed, closing))
                    end = match.end()
                out.append(text[end:])
                candidate = ''.join(out)
            else:
                candidate = self._process(text, deadline)
            if not smaller(text, candidate):
                return original('no_safe_reduction')
            return {'proposal': candidate, 'engines': ['caveman'], 'status': 'candidate'}
        except subprocess.TimeoutExpired:
            return original('timeout')
        except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
            return original('engine_error')
        finally:
            self.slots.release()


compressor = CavemanCompressor()

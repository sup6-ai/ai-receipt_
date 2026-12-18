"""Automatic private capture of completed Copilot answers. Team sharing is separate.
Read only the transcript supplied by the active hook; unknown shapes fail open.
"""
import json
import os
import re
import sys
import time
import tempfile
from client import HOME
from pathlib import Path
from analysis_rules import fingerprint
from features import SECRET
from local_cache import lookup, remember

# General standalone response candidates. The transcript contract, secret
# check, opt-in, workspace scope and user review replace topic allowlists.
_CACHE_MODEL = 'copilot-standalone-answer-v2'


def topic(prompt):
    """Compatibility helper: no predefined subjects or question grammar."""
    if not isinstance(prompt,str) or not prompt.strip() or SECRET.search(prompt):return None
    return 'standalone'


def scope(config, payload, name):
    cwd = payload.get('cwd')
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    return fingerprint([config['url'], config['user'].get('org_id'),config['user']['id'],
                        os.path.normcase(str(Path(cwd).resolve())), name])


def eligible(config, payload):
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


def path_for(payload, debug=lambda msg: None):
    from local_agents import discover

    sid = payload.get("session_id") or payload.get("sessionId")
    value = payload.get("transcript_path") or payload.get("transcriptPath")

    if not isinstance(sid, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,160}", sid
    ):
        debug("Invalid session ID")
        return None

    if not isinstance(value, str) or not value:
        debug("Missing transcript path")
        return None

    path = Path(value)

    if not path.is_absolute() or ".." in path.parts:
        debug("Expected an absolute local file path")
        return None

    # Codex CLI rollout transcript. Only allow paths under the active Codex
    # session roots discovered by this integration.
    codex_roots = discover().get('codex', ([],))[0]
    codex_session = path.name.startswith('rollout-') and path.suffix == '.jsonl' and any(
        path.is_relative_to(root.resolve()) for root in codex_roots if root.exists()
    )

    if codex_session:
        try:
            resolved = path.resolve(strict=True)
            if resolved != path or not path.is_file():
                debug('Redirected path or non-file')
                return None
            return path
        except (OSError, RuntimeError, ValueError) as exc:
            debug('Cannot open Codex transcript: ' + type(exc).__name__)
            return None

    # Modern Copilot transcript locations
    roots = list(discover()["copilot"][0])

    if os.getenv("COPILOT_HOME"):
        roots.append(
            Path(os.environ["COPILOT_HOME"]) / "session-state"
        )

    modern = any(
        path == root / sid / "events.jsonl"
        for root in roots
    )

    # Older VS Code transcript locations
    appdata = os.getenv("APPDATA")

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

    if not (modern or legacy):
        debug(
            f"Unsupported location: events={path.name == 'events.jsonl'}, "
            f"session folder matches={path.parent.name == sid}"
        )
        return None

    try:
        if path.resolve(strict=True) != path or not path.is_file():
            debug("Redirected path or non-file")
            return None

        return path

    except (OSError, RuntimeError, ValueError) as exc:
        debug("Cannot open transcript: " + type(exc).__name__)
        return None


def read_turn(payload, debug=lambda msg: None, latest=False):

    def skip(reason):
        debug("Cache skipped - " + reason)
        return None

    path = path_for(payload, debug)

    if path is None:
        return skip("Transcript no longer available")

    if path.name.startswith('rollout-'):
        try:
            with path.open('rb') as stream:
                return _read_codex_turn(stream, payload, debug, latest)
        except (ValueError, OSError, TypeError, AttributeError):
            return skip('Invalid Codex transcript')

    # Read JSONL incrementally instead of refusing a long conversation solely
    # because its total file size grew. Keep only the header and latest turn.
    # A configurable per-event/per-turn resource budget protects the hook.
    try:
        budget = int(os.environ.get('AI_RECEIPT_TRANSCRIPT_TURN_BYTES', '4000000'))
        if budget < 1:
            return skip('Invalid transcript resource budget')
        header_row = None
        rows = []
        size = 0
        overflow = False
        seen_user = False
        with path.open('rb') as f:
            while True:
                line = f.readline(budget + 1)
                if not line:
                    break
                if len(line) > budget:
                    return skip('Transcript event exceeds resource budget')
                if not line.strip():
                    continue
                row = json.loads(line.decode('utf-8-sig'))
                if (not isinstance(row, dict) or not isinstance(row.get('type'), str)
                        or not isinstance(row.get('data'), dict)):
                    return skip('Unsupported event format')
                if header_row is None:
                    header_row = row
                if row['type'] == 'user.message':
                    if latest:
                        rows = [header_row] if row is not header_row else []
                        size = 0
                        overflow = False
                    elif seen_user:
                        return skip('More than one user message')
                    seen_user = True
                size += len(line)
                if size > budget:
                    overflow = True
                    continue
                rows.append(row)
        if overflow:
            return skip('Latest turn exceeds resource budget')
    except (OSError, ValueError, UnicodeError) as exc:
        return skip(type(exc).__name__)

    # Shape-only diagnostics: no prompt, response, full paths or credentials.
    shapes = {}
    for r in rows:
        if isinstance(r, dict):
            k = r.get('type')
            if isinstance(k, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', k):
                shapes[k] = shapes.get(k, 0) + 1
    debug('Transcript event counts: ' + json.dumps(shapes, sort_keys=True))
    if not rows or any(
        not isinstance(r, dict)
        or not isinstance(r.get("type"), str)
        or not isinstance(r.get("data"), dict)
        for r in rows
    ):
        return skip("Empty or unsupported event format")

    kinds = [r["type"] for r in rows]
    header = rows[0]["data"]

    # Validate conversation identity
    if kinds[0] != "session.start" or header.get("version") != 1:
        return skip("Unsupported session header or version")

    if header.get("sessionId") != (payload.get("session_id") or payload.get("sessionId")):
        return skip("Session ID mismatch")

    # Private reuse can capture the latest completed text-only exchange, even in
    # an existing chat. Team sharing retains the stricter standalone rule.
    if latest:
        user_indices = [i for i,k in enumerate(kinds) if k == 'user.message']
        if not user_indices:
            return skip('No user message')
        rows = rows[user_indices[-1]:]
        kinds = [r['type'] for r in rows]

    # Reject incomplete responses
    stop = payload.get("stopReason", payload.get("stop_reason"))

    if stop not in (None, "end_turn") or any(
        r["type"] in ("abort", "session.error")
        or r["data"].get("aborted")
        for r in rows
    ):
        return skip("Interrupted or failed turn")

    # Avoid caching context-dependent tool responses
    if any(
        k.startswith(("tool.", "external_tool.", "subagent."))
        for k in kinds
    ):
        return skip("Tool or subagent activity")

    users = kinds.count("user.message")
    reply_indices = [i for i, r in enumerate(rows) if r['type'] == 'assistant.message' and isinstance(r['data'].get('content'), str) and r['data']['content'].strip()]
    replies = len(reply_indices)

    if users != 1 or replies == 0 or (not latest and replies != 1):
        return skip(
            f"Expected one exchange, users={users}, replies={replies}"
        )

    i = kinds.index("user.message")
    j = reply_indices[-1]
    if any(r["type"] == "assistant.message" and (r["data"].get("toolRequests") or r["data"].get("parentToolCallId") or r.get("agentId")) for r in rows):
        return skip("Tool requests or nested agent reply")

    if i >= j:
        return skip("Wrong message order")

    user = rows[i]["data"]
    reply = rows[j]["data"]

    # Copilot may represent absent optional collections as null, [], or {}.
    # Do not mistake an empty collection for an actual attachment/tool request.
    attachments = user.get("attachments")
    requests = reply.get("toolRequests")
    def empty_collection(value):
        return value is None or (isinstance(value, (list, dict)) and not value)
    if (not latest and not empty_collection(attachments)) or not empty_collection(requests):
        # Shape-only diagnostics; never log attachment names or tool arguments.
        def shape(value):
            return type(value).__name__ + (f"({len(value)})" if isinstance(value, (list, dict, str)) else "")
        return skip("Attachments or tool requests: attachments=" + shape(attachments)
                    + ", toolRequests=" + shape(requests))

    if latest and not empty_collection(attachments):
        debug("Private capture: attachment metadata present; sharing remains restricted")

    if rows[j].get("agentId") or reply.get("parentToolCallId"):
        return skip("Nested agent reply")

    if any(rows[n]["data"].get("phase") not in (None, "response", "final_answer") for n in reply_indices):
        return skip("Non-final reply phase")

    # Confirm completion
    tail = [
        k for k in kinds[j + 1:]
        if k not in ("hook.start", "hook.end", "assistant.usage")
    ]

    if "assistant.turn_start" in tail:
        return skip("Another turn started")

    if not any(
        k in ("assistant.turn_end", "session.idle")
        for k in tail
    ):
        if stop != "end_turn" or any(k not in ("session.shutdown", "session.usage_info", "assistant.usage", "session.info") for k in tail):
            return skip("Completion unconfirmed")

    # Extract the actual question and answer
    prompt = user.get("content")
    answer = "\n\n".join(rows[n]["data"]["content"] for n in reply_indices)

    if not topic(prompt) or not isinstance(answer, str) or not answer.strip():
        return skip("Missing text or ineligible prompt")

    if len(answer) > 100000 or SECRET.search(answer):
        return skip("Sensitive or oversized answer")

    return prompt, answer


def _read_codex_turn(stream, payload, debug, latest):
    """Keep only the latest exchange. Never publish Codex turns to the team."""
    if not latest:
        return None
    sid = payload.get('session_id') or payload.get('sessionId')
    header = json.loads(stream.readline(1048576))
    if header.get('type') != 'session_meta' or header['payload'].get('id') != sid:
        return None
    prompt = answer = None
    previous = None
    unsafe = False
    budget = int(os.environ.get('AI_RECEIPT_TRANSCRIPT_TURN_BYTES', '4000000'))
    if budget <= 0:
        return None
    while line := stream.readline(budget + 1):
        if len(line) > budget:
            return None
        row = json.loads(line)
        event = row.get('payload') or {}
        kind = event.get('type', '')
        if row.get('type') == 'response_item':
            if 'call' in kind or kind.startswith('tool'):
                unsafe = True
        elif row.get('type') == 'event_msg':
            if kind == 'user_message':
                previous = (prompt, answer, unsafe)
                prompt = event.get('message')
                answer = None
                unsafe = any(event.get(k) for k in ('images', 'local_images', 'attachments', 'files'))
            elif kind in ('turn_aborted','request_failed','error') or event.get('error') or 'tool_call' in kind or 'subagent' in kind:
                unsafe = True
            elif kind == 'agent_message' and event.get('phase') == 'final_answer':
                answer = event.get('message')
    # Some clients append the incoming prompt before dispatching the hook.
    # Only the immediately preceding exchange can match the pending submission.
    incoming = payload.get('prompt')
    if (previous and answer is None and not unsafe and isinstance(prompt, str)
            and isinstance(incoming, str) and prompt.rstrip('\r\n') == incoming.rstrip('\r\n')):
        prompt, answer, unsafe = previous
    if unsafe or not topic(prompt) or not isinstance(answer, str) or not answer.strip():
        return None
    if SECRET.search(answer) or len(answer) > 100000:
        return None
    return prompt.rstrip(chr(13) + chr(10)), answer


def previous_codex_turn(config, payload):
    """Resolve a missing rollout path from the active session ID only."""
    from local_agents import discover
    sid = payload.get('session_id') or payload.get('sessionId')
    if not isinstance(sid, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,160}', sid):
        return False
    if not _submission_path(payload).is_file():
        return False
    event = dict(payload)
    if not (event.get('transcript_path') or event.get('transcriptPath')):
        for root in discover()['codex'][0]:
            path = next(root.rglob(f'rollout-*-{sid}.jsonl'), None)
            if path:
                event['transcript_path'] = str(path)
                break
    return capture(config, event)


def capture(config, payload):
    from datetime import datetime

    log_file = HOME / "cache_debug.log"

    def debug(message):
        try:
            HOME.mkdir(parents=True, exist_ok=True)
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now()} | {message}\n")
        except OSError:
            pass

    debug("Agent stop received")

    payload = dict(payload)

    fields = [
        ("session_id", "sessionId"),
        ("transcript_path", "transcriptPath"),
        ("stop_hook_active", "stopHookActive")
    ]

    for target, alias in fields:
        if alias in payload:
            if target in payload and payload[target] != payload[alias]:
                debug("Conflicting hook fields")
                return False

            payload[target] = payload[alias]

    debug(f"Available fields: {list(payload.keys())}")

    if not eligible(config, payload):
        debug("Cache eligibility failed")
        return False

    if payload.get("stop_hook_active"):
        debug("Stop hook already active")
        return False

    if not payload.get("transcript_path"):
        debug("Transcript path missing")
        return False

    path = path_for(payload,debug)

    if path is None:
        debug("Transcript path validation failed")
        return False

    debug("Transcript path accepted")

    turn = read_turn(payload, debug, latest=True)
    # A Stop callback may precede a final buffered transcript write. Bounded retry.
    if not turn and payload.get('stopReason', payload.get('stop_reason')) == 'end_turn':
        for delay in (0.15, 0.35):
            time.sleep(delay)
            turn = read_turn(payload, debug, latest=True)
            if turn:
                break

    if not turn:
        debug("Transcript format or eligibility check failed")
        return False

    prompt, answer = turn

    debug(f"Prompt length: {len(prompt)}")
    debug(f"Answer length: {len(answer)}")

    # Bind the capture to the account that submitted this prompt. A stop from
    # account A must never publish to account B after reconnecting.
    if not config.get('token') or not consume_submission(config, payload, prompt):
        debug('Capture skipped: no matching submission for the active device/account')
        return False
    from shared_cache import private_publish, native_publish
    try:
        saved = private_publish(prompt, answer, config, payload)
        debug(f"Private answer automatically published: {saved}")
    except Exception as error:
        debug(f"Private publication error: {type(error).__name__} HTTP={getattr(error, 'code', 'n/a')}")
        saved = False
    private_saved = saved
    shared = False
    # Shared publication remains separate: no cross-member disclosure without policy.
    if config.get('matching_consent') and config.get('auto_share_answers') is True and read_turn(payload, latest=False) == turn:
        try:
            shared = native_publish(prompt, answer, config, payload)
            debug(f"Team answer automatically published: {shared}")
            saved = saved or shared
        except Exception as error:
            debug(f"Team publication error: {type(error).__name__} HTTP={getattr(error, 'code', 'n/a')}")
    if saved:
        # The exact answer is already stored. Indexing is additive/best-effort.
        try:
            import semantic_cache
            indexed = semantic_cache.index(prompt, config, payload, private_saved, shared)
            debug(f"Semantic answer vectors indexed: {indexed}")
        except Exception as error:
            debug(f"Semantic indexing error: {type(error).__name__}")
        return True
    # Preserve the previous encrypted local cache only as a fallback when the
    # server is unavailable and the user enabled local caching.
    if not (config.get('cache_enabled') and config.get('auto_cache') and config.get('cache_policy_v2')):
        return False
    try:
        from client import request
        me = request('/api/me', config=config, timeout=5)
        if me.get('id') != config['user']['id'] or me.get('org_id') != config['user'].get('org_id'):
            debug('Private capture skipped: active identity changed')
            return False
    except Exception:
        debug('Private capture skipped: device authorisation unavailable')
        return False
    key = scope(config, payload, topic(prompt))

    if not key:
        debug("Workspace scope unavailable")
        return False

    try:
        saved = remember(
            prompt,
            _CACHE_MODEL,
            answer,
            key,
            config.get("semantic", False)
        )

        debug(f"Answer stored: {saved}")
        return saved

    except Exception as error:
        debug(f"Storage error: {type(error).__name__}")
        return False


def find(config, payload, prompt, embedding=None):
    name = topic(prompt)
    if not name or not eligible(config, payload) or not config.get("cache_enabled") or not config.get("cache_policy_v2") or not config.get("auto_cache"):
        return None, None
    key = scope(config, payload, name)
    if not key:
        return None, None
    return lookup(prompt, _CACHE_MODEL, key, embedding)


def _submission_path(payload):
    sid = payload.get('session_id') or payload.get('sessionId')
    if not isinstance(sid, str) or not sid or len(sid) > 512:
        return None
    return HOME / 'pending_turns' / (fingerprint(sid) + '.json')


def _binding(config):
    user = config.get('user') or {}
    return fingerprint([config.get('url'), config.get('token'), user.get('org_id'), user.get('id')])


def remember_submission(config, payload, prompt):
    """Store only digests, never actual prompt text or credentials."""
    path = _submission_path(payload)
    if path is None or not config.get('token'):
        return False
    try:
        if not eligible(config, payload) or not topic(prompt):
            path.unlink(missing_ok=True)
            return False
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        now = time.time()
        # Remove expired markers; the directory is dedicated to AI Receipt.
        for old in path.parent.glob('*.json'):
            try:
                if now - old.stat().st_mtime > 86400:
                    old.unlink(missing_ok=True)
            except OSError:
                pass
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='turn-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'binding': _binding(config), 'prompt': fingerprint(prompt), 'created': now}, f)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        return True
    except OSError:
        return False


def discard_submission(payload):
    path = _submission_path(payload)
    if path is not None:
        try: path.unlink(missing_ok=True)
        except OSError: pass


def consume_submission(config, payload, prompt):
    from client import load
    from shared_cache import same_pairing
    path = _submission_path(payload)
    if path is None:
        return False
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        current = load()
        return (same_pairing(config, current) and eligible(current, payload)
                and data.get('binding') == _binding(config)
                and data.get('prompt') == fingerprint(prompt)
                and 0 <= time.time() - float(data['created']) <= 86400)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    finally:
        discard_submission(payload)


def mark_reuse_rejected(config, payload, prompt, approved=None):
    """Skip a second review and optionally bind an explicitly approved rewrite."""
    path = _submission_path(payload)
    if path is None: return
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('binding') == _binding(config) and data.get('prompt') == fingerprint(prompt):
            data['reuse_rejected'] = True
            data['approved_digest'] = fingerprint([payload.get('cwd'), approved]) if approved else None
            path.write_text(json.dumps(data), encoding='utf-8')
    except (OSError, ValueError):
        pass

def reuse_rejected(config, payload, prompt):
    path = _submission_path(payload)
    if path is None: return False
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return bool(data.get('reuse_rejected') and data.get('binding') == _binding(config)
                    and data.get('prompt') == fingerprint(prompt) and 0 <= time.time()-float(data['created']) <= 86400)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def take_approved_digest(config, payload, prompt):
    if not reuse_rejected(config, payload, prompt):
        return None
    path = _submission_path(payload)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if data.get('binding') != _binding(config) or data.get('prompt') != fingerprint(prompt):
            return None
        digest = data.get('approved_digest')
        if digest:
            discard_submission(payload)
        return digest
    except (OSError, ValueError):
        return None

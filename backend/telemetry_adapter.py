# Module-level docstring explaining that this adapter extracts only allowlisted telemetry metadata and leaves missing counts unknown.
"""Copilot metadata adapter inspired by TraceRoost's token and span helpers.
Only allowlisted metadata is returned; missing counts remain unknown.
"""
# Import base64 to decode OTLP/protobuf base64-encoded trace and span IDs into raw bytes.
import base64
# Import re to validate fixed-length hexadecimal trace and span ID strings.
import re


# Why we need it: Different AI tools and SDKs emit equivalent metadata under different attribute key names.
# What it does: Iterates through candidate `keys` in priority order and returns the first non-None, non-empty attribute value.
def first(a, *keys):
    # Check each candidate attribute key in preference order.
    for key in keys:
        # Return the value as soon as a non-missing, non-empty entry is found.
        if a.get(key) is not None and a[key] != '':
            # Yield the first populated attribute value.
            return a[key]
    # Return `None` when none of the candidate keys contain a usable value.
    return None


# Why we need it: Token and latency metrics arrive under varied attribute names and may be strings, floats, booleans, or out-of-range numbers.
# What it does: Searches `keys` for the first valid non-negative integer count (`0 <= n <= 2**63 - 1`), rejecting booleans and fractional floats.
def count(a, *keys):
    # Try each candidate metric attribute key in order.
    for key in keys:
        # Guard against non-numeric strings, `None`, or overflow errors when converting to `int`.
        try:
            # Fetch the candidate attribute value.
            value = a.get(key)
            # Skip booleans since `isinstance(True, int)` is true in Python and `int(True)` would silently produce `1`.
            if isinstance(value, bool):
                # Ignore boolean flags when looking for numeric counts.
                continue
            # Parse the candidate value into an integer.
            n = int(value)
            # Accept non-negative 64-bit integers and reject non-integral floats (where `value != int(value)`).
            if 0 <= n <= 2**63-1 and (not isinstance(value, float) or value == n):
                # Return the first valid integer metric found.
                return n
        # Ignore unparseable values and continue checking fallback keys.
        except (ValueError, TypeError, OverflowError):
            # Move on to the next candidate key.
            pass
    # Return `None` if no candidate key held a valid non-negative integer.
    return None


# Why we need it: Normalizes prompt, completion, and prompt-cache token counters across OpenTelemetry GenAI and local tool attribute schemas.
# What it does: Extracts `(input, output, cache_read, cache_write)` token counts and reconciles input totals when cache tokens were excluded.
def token_counts(a):
    # Read input/prompt token count across standard GenAI and provider-specific attribute names.
    i = count(a, 'gen_ai.usage.input_tokens', 'input_tokens', 'prompt_tokens', 'input_token_count')
    # Read output/completion token count across standard GenAI and provider-specific attribute names.
    o = count(a, 'gen_ai.usage.output_tokens', 'output_tokens', 'completion_tokens', 'output_token_count')
    # Read cached input token count (cache hits) from supported attribute keys.
    read = count(a, 'gen_ai.usage.cache_read.input_tokens', 'cache_read_tokens', 'cached_token_count')
    # Read cache-creation token count (cache writes) from supported attribute keys.
    write = count(a, 'gen_ai.usage.cache_write.input_tokens', 'gen_ai.usage.cache_creation.input_tokens', 'cache_creation_tokens')
    # Copilot normally includes cache tokens in input; only adjust inconsistent totals.
    # When reported input tokens are smaller than combined cache read/write tokens, add cache tokens so `i` represents total input.
    if i is not None and i < (read or 0) + (write or 0):
        # Add reported cache read and write counts into the total input token count.
        i += (read or 0) + (write or 0)
    # Return the normalized 4-tuple of token counts (with `None` for any unreported metric).
    return i, o, read, write


# Why we need it: Span classification needs a canonical GenAI operation even when exporters encode it only in the span name prefix.
# What it does: Returns `gen_ai.operation.name` if present, or infers `chat`, `execute_tool`, or `invoke_agent` from the span's `name`.
def operation(span, a):
    # Prefer the explicit OpenTelemetry GenAI operation attribute when present.
    op = a.get('gen_ai.operation.name')
    # Return the explicit operation name if non-empty.
    if op:
        # Use the explicit operation attribute directly.
        return op
    # Fall back to inspecting the span name string when the operation attribute is missing.
    name = str(span.get('name', ''))
    # Check whether the span name equals or starts with a known GenAI operation verb followed by a space.
    for candidate in ('chat', 'execute_tool', 'invoke_agent'):
        # Match exact operation name or OpenTelemetry `<op> <target>` naming convention.
        if name == candidate or name.startswith(candidate + ' '):
            # Return the matched canonical operation name.
            return candidate
    # Return `None` for spans that do not map to a recognized GenAI operation.
    return None


# Why we need it: GitHub Copilot telemetry can originate from several VS Code / Copilot service names, provider attributes, or `copilot_chat.*` keys.
# What it does: Returns `True` if resource or span metadata matches known GitHub Copilot OTel signatures.
def copilot(resource, a):
    # Normalize the resource's `service.name` to lowercase for case-insensitive matching.
    service = str(resource.get('service.name', '')).lower()
    # Identify Copilot via known service names, `github` provider attribute, or any `copilot_chat.*` span attribute.
    return (service in {'copilot-chat', 'github-copilot', 'vscode-agent-host', 'copilot', 'github-copilot-chat'}
            or str(a.get('gen_ai.provider.name', '')).lower() == 'github'
            or any(k.startswith('copilot_chat.') for k in a))


# Why we need it: OTLP JSON exports encode trace/span IDs either as hex strings or base64 byte strings, and all-zero IDs are invalid per OTel spec.
# What it does: Validates and normalizes a trace or span ID of `size` bytes to a non-zero lowercase hex string, or returns `None`.
def span_id(value, size):
    # Reject non-string IDs immediately.
    if not isinstance(value, str):
        # Return `None` for missing or wrongly typed IDs.
        return None
    # Handle fixed-width hexadecimal strings (2 hex chars per byte).
    if re.fullmatch(r'[0-9a-fA-F]{%d}' % (size*2), value):
        # Normalize to lowercase hex and reject all-zero IDs (`int(value, 16) == 0`).
        return value.lower() if int(value, 16) else None
    # Otherwise try strict base64 decoding (used by protobuf-JSON OTLP encoders).
    try:
        # Decode `value` strictly, rejecting non-base64 characters or bad padding.
        raw = base64.b64decode(value, validate=True)
        # Convert to lowercase hex only if decoded byte length equals `size` and at least one byte is non-zero.
        return raw.hex() if len(raw) == size and any(raw) else None
    # Return `None` if base64 decoding fails due to invalid characters or type errors.
    except (ValueError, TypeError):
        # Reject malformed base64 ID strings.
        return None


# Why we need it: Downstream metrics and filtering attribute each span to a specific coding assistant integration source.
# What it does: Maps resource service names and Copilot signatures to canonical `*-local-log` or `*-otel` platform identifiers, or `None`.
def platform_source(resource, a):
    # Normalize the OpenTelemetry `service.name` attribute to lowercase.
    service = str(resource.get('service.name', '')).lower()
    # Preserve synthetic service names emitted by local log importers verbatim.
    if service in {'claude-local-log','codex-local-log','copilot-local-log','cursor-local-log'}:
        # Return the local-log platform source identifier directly.
        return service
    # Detect GitHub Copilot spans via service, provider, or Copilot-specific attribute prefixes.
    if copilot(resource, a):
        # Tag Copilot OTel spans with the canonical `copilot-otel` source.
        return 'copilot-otel'
    # Match remaining supported coding agent OTel service names to `<platform>-otel`.
    for platform, names in {
        'claude': {'claude-code','claude_code'}, 'codex': {'codex','codex-cli','codex_cli'},
        'gemini': {'gemini-cli','gemini_cli'}, 'cursor': {'cursor','cursor-agent'},
        'opencode': {'opencode'}, 'antigravity': {'antigravity','antigravity-cli'}
    }.items():
        # Return `<platform>-otel` if the service name matches any alias for `platform`.
        if service in names:
            # Return the canonical OTel platform source string.
            return platform+'-otel'
    # Return `None` when the span does not come from a recognized supported platform.
    return None

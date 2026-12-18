"""Copilot metadata adapter inspired by TraceRoost's token and span helpers.
Only allowlisted metadata is returned; missing counts remain unknown.
"""
import base64
import re


def first(a, *keys):
    for key in keys:
        if a.get(key) is not None and a[key] != '':
            return a[key]
    return None


def count(a, *keys):
    for key in keys:
        try:
            value = a.get(key)
            if isinstance(value, bool):
                continue
            n = int(value)
            if 0 <= n <= 2**63-1 and (not isinstance(value, float) or value == n):
                return n
        except (ValueError, TypeError, OverflowError):
            pass
    return None


def token_counts(a):
    i = count(a, 'gen_ai.usage.input_tokens', 'input_tokens', 'prompt_tokens', 'input_token_count')
    o = count(a, 'gen_ai.usage.output_tokens', 'output_tokens', 'completion_tokens', 'output_token_count')
    read = count(a, 'gen_ai.usage.cache_read.input_tokens', 'cache_read_tokens', 'cached_token_count')
    write = count(a, 'gen_ai.usage.cache_write.input_tokens', 'gen_ai.usage.cache_creation.input_tokens', 'cache_creation_tokens')
    # Copilot normally includes cache tokens in input; only adjust inconsistent totals.
    if i is not None and i < (read or 0) + (write or 0):
        i += (read or 0) + (write or 0)
    return i, o, read, write


def operation(span, a):
    op = a.get('gen_ai.operation.name')
    if op:
        return op
    name = str(span.get('name', ''))
    for candidate in ('chat', 'execute_tool', 'invoke_agent'):
        if name == candidate or name.startswith(candidate + ' '):
            return candidate
    return None


def copilot(resource, a):
    service = str(resource.get('service.name', '')).lower()
    return (service in {'copilot-chat', 'github-copilot', 'vscode-agent-host', 'copilot', 'github-copilot-chat'}
            or str(a.get('gen_ai.provider.name', '')).lower() == 'github'
            or any(k.startswith('copilot_chat.') for k in a))


def span_id(value, size):
    if not isinstance(value, str):
        return None
    if re.fullmatch(r'[0-9a-fA-F]{%d}' % (size*2), value):
        return value.lower() if int(value, 16) else None
    try:
        raw = base64.b64decode(value, validate=True)
        return raw.hex() if len(raw) == size and any(raw) else None
    except (ValueError, TypeError):
        return None


def platform_source(resource, a):
    service = str(resource.get('service.name', '')).lower()
    if service in {'claude-local-log','codex-local-log','copilot-local-log','cursor-local-log'}:
        return service
    if copilot(resource, a): return 'copilot-otel'
    for platform, names in {
        'claude': {'claude-code','claude_code'}, 'codex': {'codex','codex-cli','codex_cli'},
        'gemini': {'gemini-cli','gemini_cli'}, 'cursor': {'cursor','cursor-agent'},
        'opencode': {'opencode'}, 'antigravity': {'antigravity','antigravity-cli'}
    }.items():
        if service in names: return platform+'-otel'
    provider_sources = {
        'openai': 'openai', 'anthropic': 'anthropic', 'gemini': 'gemini',
        'google': 'gemini', 'google.genai': 'gemini',
        'mistral': 'mistral', 'deepseek': 'deepseek', 'xai': 'xai',
        'cohere': 'cohere', 'aws.bedrock': 'bedrock', 'vertex_ai': 'vertex-ai',
    }
    provider = str(a.get('gen_ai.provider.name', '')).lower()
    platform = provider_sources.get(provider) or provider_sources.get(service)
    if platform:
        return platform+'-otel'
    return None

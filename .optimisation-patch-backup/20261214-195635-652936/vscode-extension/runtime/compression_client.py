"""Consent-gated Caveman integration; never rewrite natural-language prompts."""
import sys
from client import request
from features import SECRET
from analysis_rules import token_estimate


def caveman_proposal(prompt, config):
    if (not isinstance(prompt, str) or not prompt.strip() or not config.get('compression_consent')
            or SECRET.search(prompt)):
        return prompt, []
    # No keyword or format filter. The backend calls native Caveman detection.
    try:
        result = request('/api/compress', {'prompt': prompt, 'consent': True}, config, timeout=9)
        candidate = result.get('proposal')
        if (result.get('status') == 'candidate' and result.get('engines') == ['caveman']
                and isinstance(candidate, str) and candidate.strip()
                and token_estimate(candidate) < token_estimate(prompt)):
            return candidate, ['caveman']
        if result.get('status') in ('unavailable', 'busy', 'timeout', 'engine_error', 'resource_limit'):
            print('AI Receipt compression: ' + result['status'], file=sys.stderr)
    except Exception as exc:
        # Do not log prompt content, response bodies or authentication secrets.
        print('AI Receipt compression unavailable: ' + type(exc).__name__, file=sys.stderr)
    return prompt, []

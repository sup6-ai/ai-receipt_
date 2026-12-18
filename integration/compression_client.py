# ==============================================================================
# File: integration/compression_client.py
# Role in project: Client-side wrapper for consent-gated prompt compression.
# Responsibilities:
#   1. Enforce client-side guards before any prompt leaves the device: the prompt
#      must be a non-empty string, `compression_consent` must be enabled, and
#      the prompt must not match any secret pattern.
#   2. Call `/api/compress` on the AI Receipt server to obtain a Caveman
#      compression candidate without doing client-side keyword rewriting.
#   3. Accept the candidate only if the server confirms `status == 'candidate'`,
#      `engines == ['caveman']`, and the candidate genuinely lowers estimated tokens.
#   4. Fail open safely by returning the original prompt on errors or non-candidate
#      statuses without ever logging prompt text or credentials.
# ==============================================================================
"""Consent-gated Caveman integration; never rewrite natural-language prompts."""
# Import `sys` so non-fatal compression diagnostics can be printed to `sys.stderr`.
import sys
# Import the authenticated HTTP request helper used to call `/api/compress`.
from client import request
# Import the compiled `SECRET` regex so prompts containing credentials or emails are never sent to compression.
from features import SECRET
# Import `token_estimate` to verify that any returned proposal actually reduces token count.
from analysis_rules import token_estimate


# Request a Caveman compression proposal for `prompt` when consented and secret-free; return `(prompt_or_candidate, engines)`.
def caveman_proposal(prompt, config):
    # Skip compression immediately if `prompt` is invalid/blank, compression consent is off, or a secret is detected.
    if (not isinstance(prompt, str) or not prompt.strip() or not config.get('compression_consent')
            or SECRET.search(prompt)):
        # Return the original prompt unchanged and an empty list of applied compression engines.
        return prompt, []
    # No keyword or format filter. The backend calls native Caveman detection.
    # Wrap the network call so server outages or timeouts degrade gracefully back to the original prompt.
    try:
        # Send the prompt and explicit consent flag to `/api/compress` with a 9-second timeout.
        result = request('/api/compress', {'prompt': prompt, 'consent': True}, config, timeout=9)
        # Extract the proposed compressed prompt string returned by the backend, if any.
        candidate = result.get('proposal')
        # Accept the candidate only when status is `'candidate'`, engine is `'caveman'`, text is non-empty, and tokens strictly decrease.
        if (result.get('status') == 'candidate' and result.get('engines') == ['caveman']
                and isinstance(candidate, str) and candidate.strip()
                and token_estimate(candidate) < token_estimate(prompt)):
            # Return the shorter candidate alongside the `['caveman']` engine tag.
            return candidate, ['caveman']
        # If the backend reported a known operational non-candidate status, surface only the status name to stderr.
        if result.get('status') in ('unavailable', 'busy', 'timeout', 'engine_error', 'resource_limit'):
            # Write a concise status notice to stderr without including any prompt or response payload.
            print('AI Receipt compression: ' + result['status'], file=sys.stderr)
    # Catch any network, HTTP, or JSON error so compression never blocks prompt handling.
    except Exception as exc:
        # Do not log prompt content, response bodies or authentication secrets.
        # Log only the exception class name to stderr so diagnostics never leak sensitive data.
        print('AI Receipt compression unavailable: ' + type(exc).__name__, file=sys.stderr)
    # Fall back to returning the original prompt and no compression engines.
    return prompt, []

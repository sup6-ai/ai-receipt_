# ==============================================================================
# File: integration/provider_adapter.py
# Purpose in our project:
#   Provides an optional, client-side Chat Completions HTTP adapter where API
#   credentials remain strictly on the caller's machine (never sent to the
#   AI Receipt backend).
# Responsibilities:
#   - Validate that the configured provider endpoint is a clean, trusted HTTPS
#     URL without embedded credentials or URL fragments.
#   - Disable automatic HTTP redirects so the `Authorization: Bearer` header
#     cannot be redirected to an untrusted host.
#   - Return a reusable `complete(model=..., prompt=...)` callable that sends a
#     non-streaming request and normalizes the answer and token usage fields.
# ==============================================================================
"""Optional non-streaming Chat Completions adapter. Credentials stay on the caller's machine."""

# Standard library modules for HTTPS requests, JSON serialization/parsing, and URL validation.
import urllib.request, json, urllib.parse


# Factory returning a `complete(model=..., prompt=...)` function bound to a validated HTTPS endpoint and bearer key.
def chat_completions(endpoint, key):
    # Parse the endpoint URL into scheme, hostname, credentials, and fragment components for validation.
    url = urllib.parse.urlsplit(endpoint)
    # Enforce HTTPS, a non-empty hostname, and absence of embedded userinfo or URL fragments.
    if (
        # Require TLS transport so the bearer API key is encrypted in transit.
        url.scheme != "https"
        # Reject relative or hostless URLs.
        or not url.hostname
        # Reject embedded URL usernames to avoid ambiguous/insecure authority strings.
        or url.username
        # Reject embedded URL passwords.
        or url.password
        # Reject URL fragments since HTTP endpoints do not use them.
        or url.fragment
    ):
        # Fail fast if the endpoint URL violates any of the transport/format checks.
        raise ValueError("Use a trusted HTTPS endpoint")

    # Custom urllib redirect handler that refuses all HTTP redirects for this adapter.
    class Direct(urllib.request.HTTPRedirectHandler):
        # Override redirect_request to return None, preventing urllib from forwarding the Bearer key elsewhere.
        def redirect_request(self, *args, **kwargs):
            # Returning None cancels redirect following and surfaces the 3xx response instead.
            return None

    # Execute a single non-streaming Chat Completions request and return normalized answer + token usage metrics.
    def complete(*, model, prompt):
        # Construct an OpenAI-compatible Chat Completions request payload with streaming disabled.
        payload = {
            # Target model identifier requested by the caller.
            "model": model,
            # Single user message wrapping the prompt string.
            "messages": [{"role": "user", "content": prompt}],
            # Disable SSE streaming so we receive one JSON response with final token usage counts.
            "stream": False,
        }
        # Build the HTTP POST request with Bearer auth and JSON content-type headers.
        req = urllib.request.Request(
            # Validated HTTPS Chat Completions endpoint URL.
            endpoint,
            # Attach the local API key and JSON media type header.
            headers={
                # Authenticate using the caller-supplied API key (kept local to this machine).
                "Authorization": "Bearer " + key,
                # Declare the request body as JSON.
                "Content-Type": "application/json",
            },
            # Encode the JSON payload to UTF-8 bytes (setting `data` makes urllib use POST).
            data=json.dumps(payload).encode(),
        )
        # Open the request using our no-redirect opener with a 120-second timeout and parse the JSON response.
        with urllib.request.build_opener(Direct()).open(req, timeout=120) as r:
            # Decode the JSON response body returned by the provider.
            result = json.load(r)
        # Extract the optional usage summary dictionary (falling back to {} if omitted).
        usage = result.get("usage") or {}
        # Return a normalized dictionary containing the assistant reply, IDs, and token counts.
        return {
            # Text content from the first completion choice message.
            "answer": result["choices"][0]["message"]["content"],
            # Provider-assigned request/completion ID if present.
            "request_id": result.get("id"),
            # Actual model name reported by the provider response.
            "model": result.get("model"),
            # Prompt/input token count reported by the provider.
            "input_tokens": usage.get("prompt_tokens"),
            # Generated completion/output token count reported by the provider.
            "output_tokens": usage.get("completion_tokens"),
            # Cached prompt tokens if the provider includes `prompt_tokens_details.cached_tokens`.
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens"
            ),
        }

    # Return the configured completion callable to the caller.
    return complete

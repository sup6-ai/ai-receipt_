"""Optional non-streaming Chat Completions adapter. Credentials stay on the caller's machine."""

import urllib.request, json, urllib.parse


def chat_completions(endpoint, key):
    url = urllib.parse.urlsplit(endpoint)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.fragment
    ):
        raise ValueError("Use a trusted HTTPS endpoint")

    class Direct(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    def complete(*, model, prompt):
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }
        req = urllib.request.Request(
            endpoint,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            },
            data=json.dumps(payload).encode(),
        )
        with urllib.request.build_opener(Direct()).open(req, timeout=120) as r:
            result = json.load(r)
        usage = result.get("usage") or {}
        return {
            "answer": result["choices"][0]["message"]["content"],
            "request_id": result.get("id"),
            "model": result.get("model"),
            "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens"),
            "cached_tokens": (usage.get("prompt_tokens_details") or {}).get(
                "cached_tokens"
            ),
        }

    return complete

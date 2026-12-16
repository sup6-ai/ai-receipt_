# Module-level docstring noting that regex checks are defense-in-depth and do not guarantee arbitrary text is safe.
"""Defense-in-depth only: secret patterns do not prove content is safe."""
# Import `re` to compile and evaluate regular-expression patterns matching common credentials and PII.
import re
# Compile a case-insensitive regex matching generic key/password/secret/token assignments, OpenAI `sk-` keys, GitHub `gh*` tokens, emails, and PEM private key headers.
SECRET=re.compile(r'(?i)(?:\b(?:api[_ -]?key|password|secret|token)\s*[:=]\s*[\w/+.-]{6,}|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9_]{16,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
# Why we need it: Routing, caching, and evaluation pipelines must reject blank values or text containing obvious secrets/emails before further processing or storage.
# What it does: Returns `True` only when `text` is a non-empty, non-whitespace string that does not match `SECRET`.
def safe_routing_text(text):
    # Verify `text` is a `str`, contains non-whitespace characters, and has no matches against the `SECRET` pattern.
    return isinstance(text,str) and bool(text.strip()) and not SECRET.search(text)

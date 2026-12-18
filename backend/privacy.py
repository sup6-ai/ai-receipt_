"""Defense-in-depth only: secret patterns do not prove content is safe."""
import re
SECRET=re.compile(r'(?i)(?:\b(?:api[_ -]?key|password|secret|token)\s*[:=]\s*[\w/+.-]{6,}|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9_]{16,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
def safe_routing_text(text):
    return isinstance(text,str) and bool(text.strip()) and not SECRET.search(text)

import re,json
def jsonc(s):
    # Strip comments and trailing commas outside quoted strings; preserve original as backup.
    pattern=r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/'
    s=re.sub(pattern,lambda m:m[0] if m[0].startswith('"') else '',s)
    s=re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])',lambda m:m[0] if m[0].startswith('"') else '',s)
    return json.loads(s or '{}')


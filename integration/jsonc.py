# ==============================================================================
# File: integration/jsonc.py
# What this file does in our project:
#   Provides a lightweight JSONC (JSON with Comments) parser for reading local
#   editor and tool configuration files (such as VS Code settings.json) that
#   allow JavaScript-style comments and trailing commas.
# What it is responsible for:
#   Safely stripping single-line (//) comments, multi-line (/* ... */) comments,
#   and trailing commas outside quoted strings before delegating to standard
#   json.loads().
# ==============================================================================

# Import `re` for regex-based comment/comma stripping and `json` for final parsing.
import re,json

# Define `jsonc(s)` to convert a JSONC-formatted string into a Python object;
# we need this because Python's built-in `json` module rejects comments and trailing commas.
def jsonc(s):
    # Strip comments and trailing commas outside quoted strings; preserve original as backup.
    # Build a regex that matches double-quoted JSON strings first (so their contents
    # stay untouched), or otherwise matches `//` single-line or `/* ... */` block comments.
    pattern=r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/'
    # Replace matched comments with an empty string while keeping any matched string literal intact.
    s=re.sub(pattern,lambda m:m[0] if m[0].startswith('"') else '',s)
    # Remove trailing commas immediately before `}` or `]` outside quoted strings
    # so standard JSON parsing succeeds on relaxed config files.
    s=re.sub(r'"(?:\\.|[^"\\])*"|,(?=\s*[}\]])',lambda m:m[0] if m[0].startswith('"') else '',s)
    # Parse the cleaned JSON string (defaulting to `'{}'` if the file was empty/comment-only).
    return json.loads(s or '{}')


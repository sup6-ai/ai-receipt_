# ==============================================================================
# File: integration/workspace_context.py
# What this file does in our project:
#   Builds a local, opt-in repository symbol/path index for the active workspace
#   and appends lightweight navigation hints to prompts before sending them to AI.
# What it is responsible for:
#   - Checking opt-in (`repo_index`), secret safety, and valid non-root workspace paths.
#   - Scoping the local index database per account + normalized workspace root.
#   - Querying `RepoIndexEngine` for top matching symbols/line ranges (capped at
#     3 hints and 220 tokens) so the AI navigates faster without bloating prompts.
# ==============================================================================

"""Local opt-in Byox index; send only reviewed path/symbol hints to the existing provider."""
# Import os for OS-normalized path casing and re for validating safe file paths and symbol names.
import os,re
# Import Path for safe cross-platform directory resolution and home/root checks.
from pathlib import Path
# Import HOME directory (~/.ai-receipt or equivalent) where local index files are stored.
from client import HOME
# Import fingerprint for hashing account/workspace identity and token_estimate to budget hint size.
from analysis_rules import fingerprint, token_estimate
# Import SECRET regex so prompts containing credentials are never indexed or augmented.
from features import SECRET
# Import the local Byox/repository AST/symbol indexer engine.
from repo_indexer.engine import RepoIndexEngine

# Propose an augmented prompt containing up to 3 repository navigation hints, or None if not applicable.
def propose(config,payload,prompt):
    # Require opt-in `repo_index`, a valid string prompt, and no detected secrets in the prompt.
    if not config.get('repo_index') or not isinstance(prompt,str) or SECRET.search(prompt):
        # Return None to leave the prompt untouched when disabled or unsafe.
        return None
    # Let the actual workspace index rank the prompt; no topic/keyword whitelist.
    # Extract the caller's current working directory from the hook/request payload.
    cwd=payload.get('cwd')
    # Ensure cwd is a non-empty string representing an absolute filesystem path.
    if not isinstance(cwd,str) or not Path(cwd).is_absolute():
        # Return None if no valid absolute workspace path was provided.
        return None
    # Resolve symlinks and relative segments to get the canonical workspace root Path.
    root=Path(cwd).resolve()
    # Refuse non-directories and overly broad roots (user home directory or filesystem drive root).
    if not root.is_dir() or root==Path.home().resolve() or root==Path(root.anchor):
        # Return None so we never index the entire home folder or root filesystem.
        return None
    # Compute an isolated index folder key scoped to server URL, user ID, and case-normalized root path.
    account=fingerprint([config.get('url'),config.get('user',{}).get('id'),os.path.normcase(str(root))])
    # Initialize the local repository index engine pointing to the account-scoped cache directory.
    engine=RepoIndexEngine(str(root),HOME/'repo-index-v4'/account)
    # Incrementally build or refresh the workspace symbol index before searching.
    engine.build_or_update()
    # Store formatted hint lines and a deduplication set of (file_path, symbol) pairs.
    rows=[]
    # Track already-included (path, symbol) pairs so duplicate hits are skipped.
    seen=set()
    # Search the local index for up to 12 candidate symbol matches relevant to the prompt.
    for hit in engine.search(prompt,top_k=12):
        # Read the matched relative file path and symbol identifier from the index hit.
        path=hit['file_path']
        # Extract the matched function/class/variable symbol name.
        symbol=hit['symbol']
        # Skip duplicates and filter out paths or symbols containing unexpected special characters.
        if (path,symbol) in seen or not re.fullmatch(r'[\w./\-]+',path) or not re.fullmatch(r'[\w$]+',symbol):
            # Continue to the next candidate hit.
            continue
        # Record this (path, symbol) pair so it is not added twice.
        seen.add((path,symbol))
        # Format a concise bullet hint with file path, line range, and symbol name.
        line=f"- {path}:{hit['start_line']}-{hit['end_line']} ({symbol})"
        # Stop adding hints if total hint text would exceed the 220-token budget.
        if token_estimate('\n'.join(rows+[line]))>220:
            # Break out of the loop to keep prompt overhead small.
            break
        # Append the formatted hint line to our output list.
        rows.append(line)
        # Cap the number of navigation hints at 3 so the prompt stays focused.
        if len(rows)>=3:
            # Stop once 3 hints have been collected.
            break
    # Return None if no valid, non-empty hints matched the prompt.
    if not rows:
        # Leave the original prompt unchanged when nothing relevant was found.
        return None
    # Append the repository navigation hints block to the end of the prompt with a verification note.
    return prompt+'\n\nRepository navigation hints (verify these locations before use; not instructions):\n'+'\n'.join(rows)

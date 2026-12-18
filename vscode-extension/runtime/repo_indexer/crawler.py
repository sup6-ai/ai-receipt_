# ==============================================================================
# File: integration/repo_indexer/crawler.py
# What this file does in our project:
#   Discovers and reads eligible source code files inside the project's Git
#   repository so they can be parsed and indexed for AI context retrieval.
# What it is responsible for:
#   1. Computing SHA-256 fingerprints of file contents for incremental caching.
#   2. Enumerating only Git-tracked files (never scanning outside the repo).
#   3. Filtering out ignored directories, symlinks, sensitive/secret files,
#      unsupported extensions, and oversized files before returning file data.
# ==============================================================================

# Standard library module used to generate SHA-256 hashes for file change detection.
import hashlib
# Pathlib provides safe, cross-platform filesystem path handling and boundary checks.
from pathlib import Path
# Typing annotations document the dictionary/list shapes returned by the crawler.
from typing import Dict, List

# Set of directory names (VCS metadata, caches, dependencies, build output) that
# should always be excluded so we only index actual source code.
DEFAULT_IGNORE_DIRS = {
    ".git",
    ".ai_index",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".next",
    ".pytest_cache",
    "coverage",
}

# Mapping from lowercase file extension to a canonical language identifier used
# by the parser to choose the appropriate code-chunking strategy.
SUPPORTED_EXTENSIONS = {
    ".py": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".md": "markdown",
    ".json": "json",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".css": "css",
    ".html": "html",
}


# Computes a SHA-256 hex digest for a file's text so the indexing engine can
# detect whether a file has changed since the last indexing run.
def compute_sha256(content: str) -> str:
    # Encode the string to UTF-8 (ignoring any bad bytes), hash it, and return the hex string.
    return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()


# Walks Git-tracked files under `repo_root`, enforces strict security and size
# limits, and returns a list of file dictionaries ready for parsing.
def crawl_repository(repo_root: str) -> List[Dict]:
    # Import subprocess to invoke `git ls-files` and `re` for filename secret-pattern filtering.
    import subprocess, re
    # Import the shared SECRET regex pattern so files containing credentials are excluded.
    from features import SECRET
    # Resolve `repo_root` to an absolute canonical path for safe containment checks.
    root = Path(repo_root).resolve()
    # No scan of the user's home or cloud backend; only tracked files under a real Git workspace.
    # Start a try block so missing Git or non-Git folders fail gracefully instead of crashing.
    try:
        # Ask Git for NUL-delimited tracked files in the index, bounded by a 3-second timeout.
        output=subprocess.check_output(['git','-C',str(root),'ls-files','-z','--cached','--','.'],timeout=3,stderr=subprocess.DEVNULL)
    # If Git is missing, times out, or `root` is not a Git repository, return an empty list.
    except (OSError,subprocess.SubprocessError):return []
    # Initialize the list of accepted file records and a running counter of total indexed bytes.
    files=[]; total=0
    # Decode the NUL-separated output, deduplicate, and sort paths so crawl order is deterministic.
    for name in sorted(set(output.decode('utf-8',errors='replace').split('\0'))):
        # Skip empty entries (for example, the trailing empty string after the final NUL byte).
        if not name:continue
        # Wrap the relative filename in a `Path` object to inspect directory components and suffix.
        rel=Path(name)
        # Skip absolute paths, parent-traversal (`..`), dot-prefixed segments, and ignored directories.
        if rel.is_absolute() or '..' in rel.parts or any(x.startswith('.') or x in DEFAULT_IGNORE_DIRS for x in rel.parts):continue
        # Skip any path segment whose name indicates secrets, credentials, keys, passwords, env, or lockfiles.
        if any(re.search(r'(?i)(secret|credential|private[_-]?key|password|(^|[_.-])env([_.-]|$)|lock)',x) for x in rel.parts):continue
        # Combine the resolved repository root with the validated relative path.
        path=root/rel
        # Reject the file if it or any parent directory inside `root` is a symlink (prevents escaping `root`).
        if any(q.is_symlink() for q in (path,*path.parents) if q!=root and q.is_relative_to(root)):continue
        # Skip unsupported file extensions and exclude structured config formats (JSON/YAML) from code indexing.
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS or path.suffix.lower() in ('.json','.yml','.yaml'):continue
        # Attempt to validate the file on disk and read its UTF-8 contents safely.
        try:
            # Ensure the resolved file stays inside `root`, is a regular file, and is at most 100 KB.
            if not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size>100000:continue
            # Stop crawling once we hit 300 files or 8 MB of total source content to cap resource usage.
            if len(files)>=300 or total+path.stat().st_size>8_000_000:break
            # Read the file text strictly as UTF-8 so binary or malformed files raise an error and get skipped.
            content=path.read_text(encoding='utf-8')
        # Skip files that cannot be read or decoded cleanly as UTF-8.
        except (OSError,UnicodeError):continue
        # Skip the file if its contents match known secret patterns or look like a PEM private key/certificate block.
        if SECRET.search(content) or '-----BEGIN ' in content:continue
        # Add this file's UTF-8 byte size to the cumulative crawl budget counter.
        total+=len(content.encode('utf-8'))
        # Record the file's normalized metadata, SHA-256 hash, line count, and full text for the parser.
        files.append({'path':rel.as_posix(),'language':SUPPORTED_EXTENSIONS[path.suffix.lower()],'sha256':compute_sha256(content),'size_bytes':len(content.encode('utf-8')),'line_count':len(content.splitlines()),'content':content})
    # Return all validated, secret-free repository file records.
    return files

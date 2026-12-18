import hashlib
from pathlib import Path
from typing import Dict, List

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


def compute_sha256(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()


def crawl_repository(repo_root: str) -> List[Dict]:
    import subprocess, re
    from features import SECRET
    root = Path(repo_root).resolve()
    # No scan of the user's home or cloud backend; only tracked files under a real Git workspace.
    try:
        output=subprocess.check_output(['git','-C',str(root),'ls-files','-z','--cached','--','.'],timeout=3,stderr=subprocess.DEVNULL)
    except (OSError,subprocess.SubprocessError):return []
    files=[]; total=0
    for name in sorted(set(output.decode('utf-8',errors='replace').split('\0'))):
        if not name:continue
        rel=Path(name)
        if rel.is_absolute() or '..' in rel.parts or any(x.startswith('.') or x in DEFAULT_IGNORE_DIRS for x in rel.parts):continue
        if any(re.search(r'(?i)(secret|credential|private[_-]?key|password|(^|[_.-])env([_.-]|$)|lock)',x) for x in rel.parts):continue
        path=root/rel
        if any(q.is_symlink() for q in (path,*path.parents) if q!=root and q.is_relative_to(root)):continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS or path.suffix.lower() in ('.json','.yml','.yaml'):continue
        try:
            if not path.resolve().is_relative_to(root) or not path.is_file() or path.stat().st_size>100000:continue
            if len(files)>=300 or total+path.stat().st_size>8_000_000:break
            content=path.read_text(encoding='utf-8')
        except (OSError,UnicodeError):continue
        if SECRET.search(content) or '-----BEGIN ' in content:continue
        total+=len(content.encode('utf-8'))
        files.append({'path':rel.as_posix(),'language':SUPPORTED_EXTENSIONS[path.suffix.lower()],'sha256':compute_sha256(content),'size_bytes':len(content.encode('utf-8')),'line_count':len(content.splitlines()),'content':content})
    return files

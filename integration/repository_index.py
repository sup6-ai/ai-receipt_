# ==============================================================================
# File: integration/repository_index.py
# What this file does in our project:
#   Builds a strictly local, Git-aware symbol index (`AI-RECEIPT-INDEX.md`)
#   for a developer's repository without uploading source code or docstrings.
# What it is responsible for:
#   1. Listing Git-tracked files via `git ls-files -z` and applying strict safety
#      filters (allowlisted extensions, size cap, symlink/traversal/secret guards).
#   2. Parsing Python files locally with `ast` to extract class and function
#      names with line numbers, and computing SHA-256 hashes per indexed file.
#   3. Writing the generated Markdown index only to `AI-RECEIPT-INDEX.md` inside
#      the repo, refusing to overwrite user-authored files without our header.
# ==============================================================================

"""Local, Git-aware repository symbol index. No raw source or docstrings uploaded.
Generates a separate Markdown reference; never overwrites AGENTS.md or native instructions.
"""
# Standard-library imports: argparse for CLI flags, ast for safe Python syntax parsing,
# hashlib for SHA-256 digests, json for safe path quoting, and subprocess for running git.
import argparse, ast, hashlib, json, subprocess
# Path provides canonical filesystem path resolution and relative-path safety checks.
from pathlib import Path

# Allowlist source extensions; avoid reading tracked credentials/configuration by default.
EXTENSIONS={'.py','.js','.jsx','.ts','.tsx','.java','.go','.rs','.c','.cpp','.h','.cs','.rb','.php','.kt','.swift'}

# Scan Git-tracked source files under `root` and return metadata rows with hashes and symbols.
def build_index(root):
    # Resolve the repository root to an absolute canonical path for containment checks.
    root=Path(root).resolve()
    # Ask Git for NUL-delimited tracked file paths so spaces/special characters are handled safely.
    files=subprocess.check_output(['git','-C',str(root),'ls-files','-z']).decode('utf-8',errors='strict').split('\0')
    # Accumulator list for indexed file records.
    rows=[]
    # Iterate through deduplicated, sorted tracked filenames for deterministic index output.
    for name in sorted(set(files)):
        # Construct the full Path to the candidate file inside the repository.
        path=root/name
        # Skip empty entries, disallowed extensions, non-files, symlinks, paths escaping root, or files > 500 KB.
        if not name or path.suffix.lower() not in EXTENSIONS or not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root) or path.stat().st_size>500_000:continue
        # Skip hidden directories/files and common dependency, build, or sensitive folders.
        if any(part.startswith('.') or part.lower() in ('vendor','node_modules','dist','build','secrets','credentials') for part in Path(name).parts):continue
        # Read and parse the file safely, ignoring unreadable, non-UTF-8, or syntactically invalid files.
        try:
            # Read raw bytes for hashing, decode as UTF-8 for AST parsing, and initialize the symbol list.
            raw=path.read_bytes(); text=raw.decode('utf-8');symbols=[]
            # Extract top-level and nested function/class definitions for Python files via AST (no code execution).
            if path.suffix=='.py':
                # Walk every node in the parsed Python Abstract Syntax Tree.
                for node in ast.walk(ast.parse(text)):
                    # Record synchronous functions, async functions, and classes.
                    if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                        # Append the symbol name, line number, and kind label.
                        symbols.append({'name':node.name,'line':node.lineno,'kind':'class' if isinstance(node,ast.ClassDef) else 'function'})
            # Record the file path, SHA-256 content hash, and symbols sorted by line number.
            rows.append({'path':name,'sha256':hashlib.sha256(raw).hexdigest(),'symbols':sorted(symbols,key=lambda s:s['line'])})
        # Skip files that fail UTF-8 decoding, OS I/O, or Python AST parsing without crashing the index build.
        except (UnicodeError,OSError,SyntaxError):continue
    # Return the complete list of indexed file dictionaries.
    return rows

# CLI entry point that validates the output target, builds the index, and writes AI-RECEIPT-INDEX.md.
def main():
    # Parse the required repository path and optional --output filename, then resolve both paths.
    p=argparse.ArgumentParser();p.add_argument('repository');p.add_argument('--output',default='AI-RECEIPT-INDEX.md');a=p.parse_args();root=Path(a.repository).resolve();out=(root/a.output).resolve()
    # Enforce that the output path stays inside the repo and is specifically named AI-RECEIPT-INDEX.md.
    if not out.is_relative_to(root) or out.name!='AI-RECEIPT-INDEX.md':p.error('Output must be AI-RECEIPT-INDEX.md inside repository')
    # Define the required marker header used to identify files generated by this tool.
    header='# AI Receipt repository symbol index\n'
    # Refuse to overwrite an existing file if it does not begin with our generated header.
    if out.exists() and not out.read_text(encoding='utf-8').startswith(header):p.error('Refusing to overwrite a user-authored file')
    # Build the symbol index rows and initialize the Markdown output lines with the header and usage note.
    rows=build_index(root);lines=[header,'Generated from tracked source. Use this only as a navigation aid; inspect actual code before editing. Python symbols are AST-derived; other languages have file entries only.\n']
    # Format each indexed file as a Markdown section followed by bulleted symbol entries.
    for row in rows:
        # Write the file path as a level-2 heading using JSON string escaping for Markdown safety.
        lines.append(f"## {json.dumps(row['path'],ensure_ascii=False)}\n")
        # Append one Markdown bullet per discovered symbol showing its kind, name, and line number.
        lines.extend(f"- {s['kind']} `{s['name']}` — line {s['line']}" for s in row['symbols'])
        # Add a blank line between file sections for clean Markdown rendering.
        lines.append('')
    # Write the assembled Markdown lines to disk as UTF-8 and print a summary count.
    out.write_text('\n'.join(lines),encoding='utf-8');print(f'Indexed {len(rows)} tracked source files in {out}')
# Standard entry-point guard so main() executes only when invoked as a script.
if __name__=='__main__':main()

"""Local, Git-aware repository symbol index. No raw source or docstrings uploaded.
Generates a separate Markdown reference; never overwrites AGENTS.md or native instructions.
"""
import argparse, ast, hashlib, json, subprocess
from pathlib import Path

# Allowlist source extensions; avoid reading tracked credentials/configuration by default.
EXTENSIONS={'.py','.js','.jsx','.ts','.tsx','.java','.go','.rs','.c','.cpp','.h','.cs','.rb','.php','.kt','.swift'}

def build_index(root):
    root=Path(root).resolve()
    files=subprocess.check_output(['git','-C',str(root),'ls-files','-z']).decode('utf-8',errors='strict').split('\0')
    rows=[]
    for name in sorted(set(files)):
        path=root/name
        if not name or path.suffix.lower() not in EXTENSIONS or not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(root) or path.stat().st_size>500_000:continue
        if any(part.startswith('.') or part.lower() in ('vendor','node_modules','dist','build','secrets','credentials') for part in Path(name).parts):continue
        try:
            raw=path.read_bytes(); text=raw.decode('utf-8');symbols=[]
            if path.suffix=='.py':
                for node in ast.walk(ast.parse(text)):
                    if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                        symbols.append({'name':node.name,'line':node.lineno,'kind':'class' if isinstance(node,ast.ClassDef) else 'function'})
            rows.append({'path':name,'sha256':hashlib.sha256(raw).hexdigest(),'symbols':sorted(symbols,key=lambda s:s['line'])})
        except (UnicodeError,OSError,SyntaxError):continue
    return rows

def main():
    p=argparse.ArgumentParser();p.add_argument('repository');p.add_argument('--output',default='AI-RECEIPT-INDEX.md');a=p.parse_args();root=Path(a.repository).resolve();out=(root/a.output).resolve()
    if not out.is_relative_to(root) or out.name!='AI-RECEIPT-INDEX.md':p.error('Output must be AI-RECEIPT-INDEX.md inside repository')
    header='# AI Receipt repository symbol index\n'
    if out.exists() and not out.read_text(encoding='utf-8').startswith(header):p.error('Refusing to overwrite a user-authored file')
    rows=build_index(root);lines=[header,'Generated from tracked source. Use this only as a navigation aid; inspect actual code before editing. Python symbols are AST-derived; other languages have file entries only.\n']
    for row in rows:
        lines.append(f"## {json.dumps(row['path'],ensure_ascii=False)}\n")
        lines.extend(f"- {s['kind']} `{s['name']}` — line {s['line']}" for s in row['symbols'])
        lines.append('')
    out.write_text('\n'.join(lines),encoding='utf-8');print(f'Indexed {len(rows)} tracked source files in {out}')
if __name__=='__main__':main()

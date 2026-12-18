import ast
import re
from typing import Dict, List


def _parse_python(file_path: str, content: str) -> Dict:
    lines = content.splitlines()
    chunks: List[Dict] = []
    imports: List[str] = []
    symbols: List[str] = []

    try:
        tree = ast.parse(content, filename=file_path)
    except SyntaxError:
        return _parse_generic(file_path, "python", content)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = node.lineno
            end = getattr(node, "end_lineno", start)
            snippet = "\n".join(lines[start - 1 : end])
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            docstring = ast.get_docstring(node) or ""

            # Capture FastAPI / Flask route decorators if present
            decorators = []
            for dec in getattr(node, "decorator_list", []):
                try:
                    decorators.append(ast.unparse(dec))
                except Exception:
                    pass

            symbols.append(node.name)
            chunks.append(
                {
                    "id": f"{file_path}::{node.name}:{start}",
                    "file_path": file_path,
                    "language": "python",
                    "kind": kind,
                    "symbol": node.name,
                    "decorators": decorators,
                    "docstring": docstring,
                    "start_line": start,
                    "end_line": end,
                    "code": snippet,
                }
            )

    if not chunks:
        return _parse_generic(file_path, "python", content)

    return {
        "imports": sorted(set(imports)),
        "symbols": symbols,
        "chunks": chunks,
    }


def _parse_js_ts(file_path: str, language: str, content: str) -> Dict:
    lines = content.splitlines()
    chunks: List[Dict] = []
    imports: List[str] = []
    symbols: List[str] = []

    import_re = re.compile(r"""import\s+.*?from\s+['"](.+?)['"]""")
    decl_re = re.compile(
        r"""^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|const)\s+([A-Za-z0-9_$]+)"""
    )

    for line in lines:
        m = import_re.search(line)
        if m:
            imports.append(m.group(1))

    # Detect top-level functions, classes, and React components
    block_starts = []
    for idx, line in enumerate(lines):
        m = decl_re.match(line)
        if m:
            block_starts.append((idx + 1, m.group(1)))

    if not block_starts:
        return _parse_generic(file_path, language, content)

    for i, (start_line, sym_name) in enumerate(block_starts):
        end_line = (
            block_starts[i + 1][0] - 1 if i + 1 < len(block_starts) else len(lines)
        )
        end_line = min(end_line, start_line + 120)
        snippet = "\n".join(lines[start_line - 1 : end_line])
        symbols.append(sym_name)
        chunks.append(
            {
                "id": f"{file_path}::{sym_name}:{start_line}",
                "file_path": file_path,
                "language": language,
                "kind": "symbol",
                "symbol": sym_name,
                "decorators": [],
                "docstring": "",
                "start_line": start_line,
                "end_line": end_line,
                "code": snippet,
            }
        )

    return {
        "imports": sorted(set(imports)),
        "symbols": symbols,
        "chunks": chunks,
    }


def _parse_generic(file_path: str, language: str, content: str) -> Dict:
    lines = content.splitlines()
    window = 60
    chunks: List[Dict] = []

    for start in range(0, max(1, len(lines)), window):
        end = min(len(lines), start + window)
        snippet = "\n".join(lines[start:end])
        if not snippet.strip():
            continue
        chunks.append(
            {
                "id": f"{file_path}::block:{start + 1}",
                "file_path": file_path,
                "language": language,
                "kind": "block",
                "symbol": f"lines_{start + 1}_{end}",
                "decorators": [],
                "docstring": "",
                "start_line": start + 1,
                "end_line": end,
                "code": snippet,
            }
        )

    return {"imports": [], "symbols": [], "chunks": chunks}


def parse_file(file_record: Dict) -> Dict:
    lang = file_record["language"]
    path = file_record["path"]
    content = file_record["content"]

    if lang == "python":
        return _parse_python(path, content)
    if lang in {"javascript", "typescript"}:
        return _parse_js_ts(path, lang, content)
    return _parse_generic(path, lang, content)
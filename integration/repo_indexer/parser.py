# ==============================================================================
# File: integration/repo_indexer/parser.py
# What this file does in our project:
#   Splits raw source code files into logical, searchable chunks (functions,
#   classes, declarations, or fixed line windows) and extracts symbols/imports.
# What it is responsible for:
#   1. Parsing Python files accurately using Python's built-in `ast` module.
#   2. Parsing JavaScript/TypeScript files using regex declaration matching.
#   3. Falling back to fixed-size line windows for other file types or syntax
#      errors so every supported file can still be indexed.
# ==============================================================================

# Built-in Abstract Syntax Tree module used to inspect Python functions, classes, and imports safely.
import ast
# Regular expression module used to detect imports and declarations in JS/TS files.
import re
# Typing helpers for structured parser return dictionaries and chunk lists.
from typing import Dict, List


# Parses a Python source file using `ast` to extract imports, top-level
# functions/classes, decorators, docstrings, and line-range code chunks.
def _parse_python(file_path: str, content: str) -> Dict:
    # Split the file content into individual lines so we can slice exact line ranges later.
    lines = content.splitlines()
    # List that will hold structured chunk dictionaries for each top-level symbol.
    chunks: List[Dict] = []
    # List of imported module names found anywhere in the Python file.
    imports: List[str] = []
    # List of top-level function and class names defined in the file.
    symbols: List[str] = []

    # Try parsing the Python source into an AST; invalid syntax falls back to generic chunking.
    try:
        # Build the AST with `file_path` attached for accurate error context if needed.
        tree = ast.parse(content, filename=file_path)
    # If the Python file cannot be parsed (e.g., partial or syntax-broken file), use generic windowing.
    except SyntaxError:
        # Return fixed-line-window chunks instead of failing the entire index build.
        return _parse_generic(file_path, "python", content)

    # Walk every node in the AST to collect all `import` and `from ... import ...` dependencies.
    for node in ast.walk(tree):
        # Handle standard `import a, b` statements.
        if isinstance(node, ast.Import):
            # Record each imported module name from the statement's alias list.
            for alias in node.names:
                # Append the fully qualified module name.
                imports.append(alias.name)
        # Handle `from module import name` statements when a module name is present.
        elif isinstance(node, ast.ImportFrom) and node.module:
            # Append the source module name.
            imports.append(node.module)

    # Iterate only over top-level statements in the module body to index functions and classes.
    for node in tree.body:
        # Check whether the top-level node is a sync function, async function, or class definition.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            # Record the 1-based starting line number of the definition.
            start = node.lineno
            # Use `end_lineno` if available (Python 3.8+), defaulting to `start` otherwise.
            end = getattr(node, "end_lineno", start)
            # Slice the exact source lines for this function or class (converting 1-based to 0-based).
            snippet = "\n".join(lines[start - 1 : end])
            # Label the chunk kind as `"class"` for classes or `"function"` for functions.
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            # Extract the node's docstring if one exists, otherwise default to an empty string.
            docstring = ast.get_docstring(node) or ""

            # Capture FastAPI / Flask route decorators if present
            # Initialize a list to hold string representations of decorators attached to this node.
            decorators = []
            # Iterate through each decorator expression in the AST node's decorator list.
            for dec in getattr(node, "decorator_list", []):
                # Convert the decorator AST node back into readable source text safely.
                try:
                    # Unparse the decorator AST node into Python syntax and store it.
                    decorators.append(ast.unparse(dec))
                # Ignore any decorator node that fails to unparse cleanly.
                except Exception:
                    # Continue processing remaining decorators without failing the chunk.
                    pass

            # Record this definition's name in the file's symbol list.
            symbols.append(node.name)
            # Append the complete chunk dictionary for this function or class.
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

    # If the Python file had no top-level classes or functions (e.g., a script or constants file),
    # fall back to generic line-window chunking so its code is still searchable.
    if not chunks:
        # Return generic line-based chunks for this Python file.
        return _parse_generic(file_path, "python", content)

    # Return deduplicated sorted imports, top-level symbols, and parsed AST chunks.
    return {
        "imports": sorted(set(imports)),
        "symbols": symbols,
        "chunks": chunks,
    }


# Parses JavaScript or TypeScript files using regular expressions to locate
# ES module imports and top-level function, class, or const declarations.
def _parse_js_ts(file_path: str, language: str, content: str) -> Dict:
    # Split the source file into lines for line-numbered regex scanning and slicing.
    lines = content.splitlines()
    # List of extracted declaration chunks.
    chunks: List[Dict] = []
    # List of imported module specifiers.
    imports: List[str] = []
    # List of discovered declaration symbol names.
    symbols: List[str] = []

    # Regex to capture the module specifier inside `import ... from '...'` statements.
    import_re = re.compile(r"""import\s+.*?from\s+['"](.+?)['"]""")
    # Regex to match top-level or exported `function`, `class`, or `const` declarations and capture their name.
    decl_re = re.compile(
        r"""^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|const)\s+([A-Za-z0-9_$]+)"""
    )

    # Scan every line to gather ES module import paths.
    for line in lines:
        # Check if the current line contains an import statement.
        m = import_re.search(line)
        # If matched, save the imported module path.
        if m:
            # Append the captured import path string.
            imports.append(m.group(1))

    # Detect top-level functions, classes, and React components
    # Store `(1_based_start_line, symbol_name)` pairs for each declaration found.
    block_starts = []
    # Walk through all lines with 0-based index to locate declaration headers.
    for idx, line in enumerate(lines):
        # Match the start of the line against the declaration regex.
        m = decl_re.match(line)
        # Record the line number (1-based) and symbol name when a declaration matches.
        if m:
            # Append the `(start_line, symbol_name)` tuple.
            block_starts.append((idx + 1, m.group(1)))

    # If no recognizable JS/TS declarations were found, fall back to generic line chunking.
    if not block_starts:
        # Return generic fixed-window chunks for this file.
        return _parse_generic(file_path, language, content)

    # Slice the code between consecutive declaration start lines to form each symbol's chunk.
    for i, (start_line, sym_name) in enumerate(block_starts):
        # End right before the next declaration starts, or at the end of the file for the last one.
        end_line = (
            block_starts[i + 1][0] - 1 if i + 1 < len(block_starts) else len(lines)
        )
        # Cap each chunk to at most 120 lines to keep indexed snippets compact.
        end_line = min(end_line, start_line + 120)
        # Extract the slice of source lines for this declaration.
        snippet = "\n".join(lines[start_line - 1 : end_line])
        # Save the symbol name to the file's symbol list.
        symbols.append(sym_name)
        # Append the chunk metadata and snippet for this JS/TS symbol.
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

    # Return deduplicated sorted imports, symbol names, and declaration chunks.
    return {
        "imports": sorted(set(imports)),
        "symbols": symbols,
        "chunks": chunks,
    }


# Fallback parser that slices any text file into fixed 60-line windows when
# language-specific parsing is unavailable or finds no top-level symbols.
def _parse_generic(file_path: str, language: str, content: str) -> Dict:
    # Split content into lines so we can step through in fixed line windows.
    lines = content.splitlines()
    # Number of lines per chunk window.
    window = 60
    # List to store non-empty line-window chunks.
    chunks: List[Dict] = []

    # Step through the file in increments of `window` lines (ensuring at least one iteration).
    for start in range(0, max(1, len(lines)), window):
        # Compute the inclusive 1-based end line clamped to the total number of lines.
        end = min(len(lines), start + window)
        # Join the lines inside the current window.
        snippet = "\n".join(lines[start:end])
        # Skip windows that contain only whitespace so we do not index blank chunks.
        if not snippet.strip():
            # Move on to the next line window.
            continue
        # Append the line-window chunk with a synthetic `lines_<start>_<end>` symbol label.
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

    # Return empty imports/symbols lists alongside the generic line-window chunks.
    return {"imports": [], "symbols": [], "chunks": chunks}


# Public dispatcher that routes a crawled file record to the parser matching
# its detected programming language.
def parse_file(file_record: Dict) -> Dict:
    # Read the normalized language label assigned by the crawler.
    lang = file_record["language"]
    # Read the repository-relative POSIX path of the file.
    path = file_record["path"]
    # Read the full UTF-8 source text of the file.
    content = file_record["content"]

    # Use the AST-based parser for Python source files.
    if lang == "python":
        # Parse Python functions, classes, decorators, docstrings, and imports.
        return _parse_python(path, content)
    # Use the regex-based declaration parser for JavaScript and TypeScript files.
    if lang in {"javascript", "typescript"}:
        # Parse JS/TS exports, functions, classes, and const declarations.
        return _parse_js_ts(path, lang, content)
    # For all other supported formats (Markdown, CSS, HTML, etc.), use fixed-window chunking.
    return _parse_generic(path, lang, content)
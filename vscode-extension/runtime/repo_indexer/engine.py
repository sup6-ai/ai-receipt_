import json
import math
import re
import time, os, tempfile
from collections import Counter
from pathlib import Path
from typing import Dict, List

from .crawler import crawl_repository
from .parser import parse_file

TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def tokenize(text: str) -> List[str]:
    """Splits snake_case and camelCase identifiers into searchable tokens."""
    raw_tokens = TOKEN_RE.findall(text)
    expanded: List[str] = []
    for tok in raw_tokens:
        expanded.append(tok.lower())
        camel_parts = re.sub(r"([a-z])([A-Z])", r"\1 \2", tok).split()
        for part in camel_parts:
            for sub in part.split("_"):
                if len(sub) > 1:
                    expanded.append(sub.lower())
    return expanded


class RepoIndexEngine:
    def __init__(self, repo_root: str, index_dir=None):
        self.repo_root = Path(repo_root).resolve()
        self.index_dir = Path(index_dir) if index_dir is not None else self.repo_root / ".ai_index"
        self.index_file = self.index_dir / "index.json"

    def build_or_update(self) -> Dict:
        existing_files: Dict[str, Dict] = {}
        if self.index_file.exists():
            try:
                old_data = json.loads(self.index_file.read_text(encoding="utf-8"))
                if isinstance(old_data, dict) and isinstance(old_data.get("files"), dict):
                    existing_files = old_data["files"]
            except Exception:
                existing_files = {}

        crawled = crawl_repository(str(self.repo_root))
        updated_files: Dict[str, Dict] = {}
        stats = {"indexed": 0, "cached": 0, "removed": 0}

        seen_paths = set()
        for f in crawled:
            path = f["path"]
            seen_paths.add(path)
            old_entry = existing_files.get(path)

            if old_entry and old_entry.get("sha256") == f["sha256"] and old_entry.get("schema")==2:
                updated_files[path] = old_entry
                stats["cached"] += 1
                continue

            parsed = parse_file(f)
            for chunk in parsed['chunks']:
                # Keep only identifier vocabulary for search, not original source text or literals.
                chunk['code']=' '.join(sorted(set(tokenize(chunk['code'])))[:180])
                chunk['decorators']=[];chunk['docstring']=''
            parsed['imports']=[]
            updated_files[path] = {
                "path": path,
                "schema": 2,
                "language": f["language"],
                "sha256": f["sha256"],
                "line_count": f["line_count"],
                "imports": parsed["imports"],
                "symbols": parsed["symbols"],
                "chunks": parsed["chunks"],
            }
            stats["indexed"] += 1

        stats["removed"] = len(set(existing_files.keys()) - seen_paths)

        index_payload = {
            "repo_root": str(self.repo_root),
            "total_files": len(updated_files),
            "total_chunks": sum(
                len(v.get("chunks", [])) for v in updated_files.values()
            ),
            "files": updated_files,
        }

        self.index_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd,tmp=tempfile.mkstemp(dir=self.index_dir,prefix='index-',suffix='.tmp')
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(index_payload,f)
            os.replace(tmp,self.index_file)
        finally:
            if os.path.exists(tmp):os.unlink(tmp)
        return {"stats": stats, "index": index_payload}

    def load_index(self) -> Dict:
        if not self.index_file.exists():
            return self.build_or_update()["index"]
        return json.loads(self.index_file.read_text(encoding="utf-8"))

    def get_repo_map(self) -> str:
        """Generates a compact architectural map for an AI prompt."""
        data = self.load_index()
        lines = [
            f"Repository Map ({data['total_files']} files, {data['total_chunks']} indexed chunks):"
        ]
        for path, meta in sorted(data["files"].items()):
            syms = ", ".join(meta.get("symbols", [])[:8])
            if len(meta.get("symbols", [])) > 8:
                syms += f" (+{len(meta['symbols']) - 8} more)"
            sym_str = f" -> [{syms}]" if syms else ""
            lines.append(f"- {path} ({meta['language']}){sym_str}")
        return "\n".join(lines)

    def search(self, query: str, top_k: int = 5) -> List[Dict]:
        """Hybrid BM25-weighted symbol, path, and code retrieval."""
        data = self.load_index()
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        all_chunks: List[Dict] = []
        for file_meta in data["files"].values():
            all_chunks.extend(file_meta.get("chunks", []))

        if not all_chunks:
            return []

        doc_freq: Counter = Counter()
        chunk_tokens_list: List[List[str]] = []
        for ch in all_chunks:
            searchable = (
                f"{ch['file_path']} {ch['symbol']} "
                f"{' '.join(ch.get('decorators', []))} "
                f"{ch.get('docstring', '')} {ch['code']}"
            )
            toks = tokenize(searchable)
            chunk_tokens_list.append(toks)
            for t in set(toks):
                doc_freq[t] += 1

        n_docs = len(all_chunks)
        scored: List[Dict] = []

        for ch, toks in zip(all_chunks, chunk_tokens_list):
            if not toks:
                continue
            tf = Counter(toks)
            symbol_tokens = set(tokenize(ch["symbol"]))
            path_tokens = set(tokenize(ch["file_path"]))

            score = 0.0
            for qt in query_tokens:
                if qt not in tf:
                    continue
                idf = math.log(
                    1 + (n_docs - doc_freq[qt] + 0.5) / (doc_freq[qt] + 0.5)
                )
                term_score = (tf[qt] / (tf[qt] + 1.5)) * idf

                if qt in symbol_tokens:
                    term_score *= 2.5
                if qt in path_tokens:
                    term_score *= 1.5
                score += term_score

            if score > 0:
                scored.append(
                    {
                        "score": round(score, 4),
                        "id": ch["id"],
                        "file_path": ch["file_path"],
                        "symbol": ch["symbol"],
                        "kind": ch["kind"],
                        "start_line": ch["start_line"],
                        "end_line": ch["end_line"],
                        "code": ch["code"],
                    }
                )

        scored.sort(key=lambda item: item["score"], reverse=True)
        return scored[:top_k]

    def get_ai_context(self, query: str, top_k: int = 3, max_chars: int = 3000) -> str:
        """Builds a compact, token-friendly context block for a prompt."""
        hits = self.search(query, top_k=top_k)
        parts: List[str] = [f"Relevant context for: {query}"]
        used = len(parts[0])

        for h in hits:
            block = (
                f"\n--- {h['file_path']}:{h['start_line']}-{h['end_line']} "
                f"({h['symbol']}, score={h['score']}) ---\n{h['code']}"
            )
            if used + len(block) > max_chars:
                break
            parts.append(block)
            used += len(block)

        return "\n".join(parts)


class OnPromptRepoIndexer:
    """Indexes/updates only when a prompt is submitted (no startup or background loop)."""

    def __init__(self, repo_root: str, min_sync_interval: float = 2.0):
        self.engine = RepoIndexEngine(repo_root)
        self.min_sync_interval = max(0.0, float(min_sync_interval))
        self._last_sync_at: float = 0.0

    def _sync_if_needed(self) -> None:
        now = time.monotonic()
        if (now - self._last_sync_at) >= self.min_sync_interval:
            self.engine.build_or_update()
            self._last_sync_at = now

    def build_prompt(self, prompt: str, top_k: int = 3, max_chars: int = 3000) -> str:
        self._sync_if_needed()
        context_block = self.engine.get_ai_context(
            query=prompt, top_k=top_k, max_chars=max_chars
        )
        return (
            f"{context_block}\n\n"
            f"Prompt:\n{prompt}\n\n"
            "Answer using the indexed code context above first."
        )
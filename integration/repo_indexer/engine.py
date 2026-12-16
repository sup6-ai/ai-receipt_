# ==============================================================================
# File: integration/repo_indexer/engine.py
# What this file does in our project:
#   Implements the core repository indexing, caching, BM25-style search, and
#   on-prompt AI context assembly engine.
# What it is responsible for:
#   1. Tokenizing snake_case and camelCase identifiers for code search.
#   2. Building and incrementally updating `.ai_index/index.json` atomically
#      using SHA-256 caching and stripped identifier-only chunk vocabularies.
#   3. Ranking code chunks with a hybrid BM25 + symbol/path boost scorer.
#   4. Formatting compact repository maps and prompt context blocks on demand.
# ==============================================================================

# Used to serialize and deserialize the persistent JSON repository index on disk.
import json
# Provides logarithmic math for Inverse Document Frequency (IDF) scoring in search.
import math
# Used for identifier tokenization and camelCase boundary splitting.
import re
# `time` supports monotonic throttling, `os` handles atomic file replacement, and `tempfile` creates safe temp files.
import time, os, tempfile
# Counts term frequencies and document frequencies for BM25 retrieval.
from collections import Counter
# Handles cross-platform filesystem paths cleanly.
from pathlib import Path
# Type hints for structured dictionaries and lists across engine methods.
from typing import Dict, List

# Import the safe Git repository crawler from the sibling module.
from .crawler import crawl_repository
# Import the language-aware code parser/chunker from the sibling module.
from .parser import parse_file

# Compiled regex matching identifier tokens (letters/underscore followed by letters/digits/underscore).
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


# Splits raw text or code into lowercase searchable tokens, breaking apart both
# camelCase and snake_case identifiers so partial word queries still match.
def tokenize(text: str) -> List[str]:
    """Splits snake_case and camelCase identifiers into searchable tokens."""
    # Extract all identifier-like substrings from the input text.
    raw_tokens = TOKEN_RE.findall(text)
    # Accumulate both full lowercase identifiers and their split sub-words.
    expanded: List[str] = []
    # Process each raw identifier token one by one.
    for tok in raw_tokens:
        # Always include the whole lowercased identifier for exact-name matches.
        expanded.append(tok.lower())
        # Insert a space between lowercase-to-uppercase transitions to split camelCase words.
        camel_parts = re.sub(r"([a-z])([A-Z])", r"\1 \2", tok).split()
        # Iterate through each camelCase word segment.
        for part in camel_parts:
            # Further split each segment on underscores to handle snake_case names.
            for sub in part.split("_"):
                # Ignore 1-character fragments to reduce search noise.
                if len(sub) > 1:
                    # Append the lowercased sub-token for partial-identifier matching.
                    expanded.append(sub.lower())
    # Return the complete list of expanded search tokens (preserving frequency for TF).
    return expanded


# Manages building, loading, summarizing, and searching the repository's local
# `.ai_index/index.json` file.
class RepoIndexEngine:
    # Initializes the engine with the repository root and optional custom index directory.
    def __init__(self, repo_root: str, index_dir=None):
        # Resolve the repository root to an absolute canonical path.
        self.repo_root = Path(repo_root).resolve()
        # Store index artifacts in the given folder or default to `<repo_root>/.ai_index`.
        self.index_dir = Path(index_dir) if index_dir is not None else self.repo_root / ".ai_index"
        # Define the full path to the persisted JSON index file.
        self.index_file = self.index_dir / "index.json"

    # Crawls the repository, reuses cached entries for unchanged schema-v2 files,
    # parses modified files, strips raw code down to identifier tokens, and writes
    # the updated index atomically to disk.
    def build_or_update(self) -> Dict:
        # Prepare a lookup table of previously indexed files so unchanged files can be reused.
        existing_files: Dict[str, Dict] = {}
        # Load the previous index if it already exists on disk.
        if self.index_file.exists():
            # Guard against corrupt or unreadable index files so rebuilding can recover cleanly.
            try:
                # Read and parse the existing `index.json` payload.
                old_data = json.loads(self.index_file.read_text(encoding="utf-8"))
                # Validate that the loaded JSON has the expected dictionary and `files` mapping.
                if isinstance(old_data, dict) and isinstance(old_data.get("files"), dict):
                    # Reuse the prior per-file index map for SHA-256 cache comparisons.
                    existing_files = old_data["files"]
            # If reading or parsing the old index fails, start fresh with an empty cache.
            except Exception:
                # Reset `existing_files` so every crawled file is re-indexed cleanly.
                existing_files = {}

        # Crawl all eligible, secret-free Git-tracked files in the repository.
        crawled = crawl_repository(str(self.repo_root))
        # Dictionary that will hold the fresh index entries for currently present files.
        updated_files: Dict[str, Dict] = {}
        # Track how many files were newly indexed, served from cache, or removed.
        stats = {"indexed": 0, "cached": 0, "removed": 0}

        # Keep track of every file path returned by the current crawl to count deletions.
        seen_paths = set()
        # Process each crawled file record.
        for f in crawled:
            # Extract the normalized repository-relative file path.
            path = f["path"]
            # Record this path as active in the current repository snapshot.
            seen_paths.add(path)
            # Look up any existing cached entry for this path.
            old_entry = existing_files.get(path)

            # Reuse the cached entry if the SHA-256 hash and index schema version (2) both match.
            if old_entry and old_entry.get("sha256") == f["sha256"] and old_entry.get("schema")==2:
                # Copy the cached metadata directly into the updated index.
                updated_files[path] = old_entry
                # Increment the cache-hit counter.
                stats["cached"] += 1
                # Skip parsing since this file has not changed.
                continue

            # Parse the new or modified file into language-aware chunks and symbols.
            parsed = parse_file(f)
            # Sanitize each parsed chunk before storing it in the persisted index.
            for chunk in parsed['chunks']:
                # Keep only identifier vocabulary for search, not original source text or literals.
                chunk['code']=' '.join(sorted(set(tokenize(chunk['code'])))[:180])
                # Clear decorators and docstrings so only sanitized identifier tokens remain on disk.
                chunk['decorators']=[];chunk['docstring']=''
            # Clear file-level imports to keep the persisted schema-v2 index minimal and private.
            parsed['imports']=[]
            # Store the sanitized schema-v2 metadata and chunks for this file.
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
            # Increment the newly-indexed file counter.
            stats["indexed"] += 1

        # Count how many previously indexed paths are no longer present in the current crawl.
        stats["removed"] = len(set(existing_files.keys()) - seen_paths)

        # Assemble the top-level JSON index payload with summary counts and per-file entries.
        index_payload = {
            "repo_root": str(self.repo_root),
            "total_files": len(updated_files),
            "total_chunks": sum(
                len(v.get("chunks", [])) for v in updated_files.values()
            ),
            "files": updated_files,
        }

        # Ensure the `.ai_index` directory exists with owner-only permissions where supported.
        self.index_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Create a temporary file in the same directory so the final `os.replace` is atomic.
        fd,tmp=tempfile.mkstemp(dir=self.index_dir,prefix='index-',suffix='.tmp')
        # Write the JSON payload to the temp file and atomically swap it into `index.json`.
        try:
            # Open the low-level file descriptor as a UTF-8 text stream and serialize the index.
            with os.fdopen(fd,'w',encoding='utf-8') as f:json.dump(index_payload,f)
            # Atomically replace `index.json` so readers never observe a half-written file.
            os.replace(tmp,self.index_file)
        # Clean up the temporary file if an error occurred before `os.replace` succeeded.
        finally:
            # Remove any leftover temporary file from disk.
            if os.path.exists(tmp):os.unlink(tmp)
        # Return both the sync statistics and the full index payload.
        return {"stats": stats, "index": index_payload}

    # Loads the index from disk, building it first if `index.json` does not exist yet.
    def load_index(self) -> Dict:
        # Build the index automatically on first access if no index file is present.
        if not self.index_file.exists():
            # Trigger a build and return the freshly constructed index dictionary.
            return self.build_or_update()["index"]
        # Read and parse the existing JSON index from disk.
        return json.loads(self.index_file.read_text(encoding="utf-8"))

    # Produces a concise file-and-symbol overview string suitable for high-level AI prompts.
    def get_repo_map(self) -> str:
        """Generates a compact architectural map for an AI prompt."""
        # Load the current repository index data.
        data = self.load_index()
        # Start the map with a header summarizing total indexed files and chunks.
        lines = [
            f"Repository Map ({data['total_files']} files, {data['total_chunks']} indexed chunks):"
        ]
        # Format each file entry in sorted path order for deterministic output.
        for path, meta in sorted(data["files"].items()):
            # Show up to the first 8 symbol names defined in this file.
            syms = ", ".join(meta.get("symbols", [])[:8])
            # Append a `(+N more)` indicator if the file defines more than 8 symbols.
            if len(meta.get("symbols", [])) > 8:
                # Append the count of omitted symbols.
                syms += f" (+{len(meta['symbols']) - 8} more)"
            # Format the symbol list suffix only if the file has symbols.
            sym_str = f" -> [{syms}]" if syms else ""
            # Add the formatted bullet line for this file and its language.
            lines.append(f"- {path} ({meta['language']}){sym_str}")
        # Join all lines into a single newline-delimited architectural summary.
        return "\n".join(lines)

    # Ranks indexed code chunks against a natural-language or identifier query
    # using BM25-inspired TF-IDF scoring plus boosts for symbol and path matches.
    def search(self, query: str, top_k: int = 5) -> List[Dict]:
        """Hybrid BM25-weighted symbol, path, and code retrieval."""
        # Load the persisted index (or build it if missing).
        data = self.load_index()
        # Expand the search query into lowercase camelCase/snake_case tokens.
        query_tokens = tokenize(query)
        # Return early with no hits if the query produced zero searchable tokens.
        if not query_tokens:
            # No valid query terms to match against.
            return []

        # Flatten all chunks across all indexed files into one searchable list.
        all_chunks: List[Dict] = []
        # Collect the chunk list from each file's metadata dictionary.
        for file_meta in data["files"].values():
            # Extend the combined chunk list with this file's chunks.
            all_chunks.extend(file_meta.get("chunks", []))

        # Return empty results if the repository currently has no indexed chunks.
        if not all_chunks:
            # Nothing indexed to search.
            return []

        # Count in how many chunks each token appears (document frequency for IDF).
        doc_freq: Counter = Counter()
        # Cache the tokenized representation of every chunk so we do not tokenize twice.
        chunk_tokens_list: List[List[str]] = []
        # Build the searchable token bag for each chunk and update document frequencies.
        for ch in all_chunks:
            # Combine file path, symbol name, decorators, docstring, and stored tokens into one string.
            searchable = (
                f"{ch['file_path']} {ch['symbol']} "
                f"{' '.join(ch.get('decorators', []))} "
                f"{ch.get('docstring', '')} {ch['code']}"
            )
            # Tokenize the combined searchable text for this chunk.
            toks = tokenize(searchable)
            # Store the chunk's token list aligned by index with `all_chunks`.
            chunk_tokens_list.append(toks)
            # Increment each unique token's document frequency once per chunk.
            for t in set(toks):
                # Record that this chunk contains token `t`.
                doc_freq[t] += 1

        # Total number of chunk documents in the index, used in the IDF formula.
        n_docs = len(all_chunks)
        # List to collect chunks with a positive relevance score.
        scored: List[Dict] = []

        # Score every chunk against the query tokens.
        for ch, toks in zip(all_chunks, chunk_tokens_list):
            # Skip empty chunks that produced no tokens.
            if not toks:
                # Move to the next chunk.
                continue
            # Compute term frequencies within this chunk.
            tf = Counter(toks)
            # Precompute unique tokens from the chunk's symbol name for weighting.
            symbol_tokens = set(tokenize(ch["symbol"]))
            # Precompute unique tokens from the chunk's file path for weighting.
            path_tokens = set(tokenize(ch["file_path"]))

            # Accumulate the total relevance score across all matching query tokens.
            score = 0.0
            # Evaluate each token in the user's query.
            for qt in query_tokens:
                # Skip query tokens that do not appear in this chunk at all.
                if qt not in tf:
                    # Continue to the next query token.
                    continue
                # Compute smoothed Inverse Document Frequency (BM25-style IDF) for `qt`.
                idf = math.log(
                    1 + (n_docs - doc_freq[qt] + 0.5) / (doc_freq[qt] + 0.5)
                )
                # Compute saturated term-frequency weight multiplied by IDF.
                term_score = (tf[qt] / (tf[qt] + 1.5)) * idf

                # Boost the score by 2.5x if the query token matches the chunk's symbol name.
                if qt in symbol_tokens:
                    # Apply symbol-name relevance multiplier.
                    term_score *= 2.5
                # Boost the score by 1.5x if the query token matches the chunk's file path.
                if qt in path_tokens:
                    # Apply file-path relevance multiplier.
                    term_score *= 1.5
                # Add this term's weighted contribution to the chunk's total score.
                score += term_score

            # Include only chunks that matched at least one query token with a positive score.
            if score > 0:
                # Append a result dictionary with rounded score and chunk location/metadata.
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

        # Sort matching chunks from highest relevance score to lowest.
        scored.sort(key=lambda item: item["score"], reverse=True)
        # Return only the top `top_k` highest-scoring hits.
        return scored[:top_k]

    # Formats the top matching search hits into a character-bounded text block
    # ready to prepend to an LLM prompt.
    def get_ai_context(self, query: str, top_k: int = 3, max_chars: int = 3000) -> str:
        """Builds a compact, token-friendly context block for a prompt."""
        # Retrieve the top `top_k` relevant chunks for the query.
        hits = self.search(query, top_k=top_k)
        # Initialize the output sections with a header echoing the user's query.
        parts: List[str] = [f"Relevant context for: {query}"]
        # Track how many characters have been used so we stay within `max_chars`.
        used = len(parts[0])

        # Append formatted hit blocks until we run out of hits or hit the character budget.
        for h in hits:
            # Format each hit with file path, line range, symbol name, score, and token vocabulary.
            block = (
                f"\n--- {h['file_path']}:{h['start_line']}-{h['end_line']} "
                f"({h['symbol']}, score={h['score']}) ---\n{h['code']}"
            )
            # Stop adding blocks if including this one would exceed `max_chars`.
            if used + len(block) > max_chars:
                # Exit the loop cleanly without truncating mid-block.
                break
            # Add the formatted chunk block to the output list.
            parts.append(block)
            # Update the running character count.
            used += len(block)

        # Join the header and selected context blocks with newlines.
        return "\n".join(parts)


# Lightweight wrapper around `RepoIndexEngine` that refreshes the index lazily
# only when a prompt is actually submitted, avoiding background daemons.
class OnPromptRepoIndexer:
    """Indexes/updates only when a prompt is submitted (no startup or background loop)."""

    # Configures the underlying index engine and minimum cooldown between syncs.
    def __init__(self, repo_root: str, min_sync_interval: float = 2.0):
        # Create the `RepoIndexEngine` bound to `repo_root`.
        self.engine = RepoIndexEngine(repo_root)
        # Clamp `min_sync_interval` to at least 0.0 seconds to prevent negative intervals.
        self.min_sync_interval = max(0.0, float(min_sync_interval))
        # Initialize the last-sync monotonic timestamp so the first prompt always syncs.
        self._last_sync_at: float = 0.0

    # Refreshes the repository index only if enough time has elapsed since the last sync.
    def _sync_if_needed(self) -> None:
        # Read the current monotonic clock timestamp (immune to wall-clock adjustments).
        now = time.monotonic()
        # Re-index only when the cooldown interval has passed.
        if (now - self._last_sync_at) >= self.min_sync_interval:
            # Run incremental crawl/parse/save on the repository.
            self.engine.build_or_update()
            # Record the completion timestamp of this sync.
            self._last_sync_at = now

    # Syncs the index if needed, retrieves relevant context, and returns the
    # complete context-enriched prompt string.
    def build_prompt(self, prompt: str, top_k: int = 3, max_chars: int = 3000) -> str:
        # Ensure the index reflects recent repository changes before searching.
        self._sync_if_needed()
        # Query the index for the top relevant chunks within the character budget.
        context_block = self.engine.get_ai_context(
            query=prompt, top_k=top_k, max_chars=max_chars
        )
        # Combine the retrieved context block, the user's original prompt, and grounding instructions.
        return (
            f"{context_block}\n\n"
            f"Prompt:\n{prompt}\n\n"
            "Answer using the indexed code context above first."
        )
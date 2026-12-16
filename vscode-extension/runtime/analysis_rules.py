# ==============================================================================
# File: integration/analysis_rules.py
# What this file does in our project:
#   Provides lightweight, deterministic text-analysis, hashing, token estimation,
#   run-compression, and similarity-scoring utilities for the integration layer.
# What it is responsible for:
#   1. Tokenizing text into normalized word lists and counting word frequencies.
#   2. Creating canonical SHA-256 fingerprints for prompts and structured objects.
#   3. Estimating token counts without calling any external tokenizer or model.
#   4. Performing basic cache-eligibility checks and proposing lossless-summary
#      compression for repeated consecutive lines.
#   5. Computing fixed-size hashed word-frequency vectors and TF-IDF cosine
#      similarity scores to rank candidate matches locally and deterministically.
# ==============================================================================
"""Deterministic helpers. No inference model or network access."""
# Standard-library imports:
# - hashlib: computes SHA-256 hashes for deterministic fingerprints and feature hashing.
# - json: serializes Python objects canonically before hashing.
# - math: provides ceil, log, and sqrt for token estimates and vector normalization.
# - re: compiles regular expressions for Unicode word extraction.
import hashlib, json, math, re
# Counter counts word occurrences per document and across documents for vectorization and TF-IDF.
from collections import Counter

# Compiled Unicode regex matching words (letters/digits/underscore plus apostrophes and hyphens)
# so tokenization behaves consistently across calls without recompiling the pattern each time.
WORDS = re.compile(r"[\w'-]+", re.UNICODE)

# Tokenizes input string `s` into lowercase words so matching and counting are case-insensitive.
# Returns the list of matched word tokens extracted by the precompiled WORDS pattern.
def words(s): return WORDS.findall(s.lower())

# Generates a deterministic SHA-256 hex digest for any JSON-serializable object `obj`.
# Uses sorted keys, unescaped Unicode, and compact separators so identical data always yields the same ID.
def fingerprint(obj): return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode()).hexdigest()

# Estimates the LLM token count of string `s` (~4 UTF-8 bytes per token, rounded up).
# Returns 0 for empty/falsy inputs so callers can safely estimate cost/size offline.
def token_estimate(s): return math.ceil(len(s.encode('utf-8'))/4) if s else 0

# Performs a fast, content-independent pre-check on prompt `s` before deeper cache capture logic runs.
# We need this guard to reject empty or non-string inputs early while reminding callers review is still required.
def cache_eligibility(s):
    """Content-independent basic check, NOT a guarantee of context equivalence.

    Actual capture requires consent and a completed standalone tool-free turn.
    The user must review the previous answer before any reuse.
    """
    # Return (True, 'Review required') only when `s` is a non-empty string after stripping whitespace;
    # otherwise reject with (False, 'Empty prompt').
    return (True,'Review required') if isinstance(s,str) and s.strip() else (False,'Empty prompt')

# Suggests collapsing 3 or more consecutive identical non-empty lines into one annotated line.
# We need this to reduce repetitive log/output noise only when doing so actually shortens the text.
def compress_runs(s):
    """Proposal only; count consecutive identical lines, never silently remove details."""
    # Split text into lines (`lines`), prepare output accumulator (`out`), and start index cursor (`i`) at 0.
    lines=s.splitlines(); out=[]; i=0
    # Walk through every line index until the end of the list is reached.
    while i<len(lines):
        # Set lookahead index `j` to inspect how many consecutive lines match `lines[i]`.
        j=i+1
        # Advance `j` while we stay in bounds and each subsequent line is identical to `lines[i]`.
        while j<len(lines) and lines[j]==lines[i]: j+=1
        # Collapse runs of 3+ identical non-blank lines into a single line with a repeat count;
        # otherwise keep the original slice unchanged so short runs and blank lines are preserved.
        out.append(lines[i]+f' [identical consecutive lines: {j-i}]' if j-i>=3 and lines[i].strip() else '\n'.join(lines[i:j]))
        # Jump `i` directly past the processed run to avoid re-scanning lines.
        i=j
    # Rejoin processed chunks with newline characters to compare against the original text length.
    result='\n'.join(out)
    # Only return the compressed version if it is strictly shorter than `s`; otherwise return `s` untouched.
    return result if len(result)<len(s) else s

# Converts string `s` into a normalized 256-dimensional hashed word-frequency vector string.
# We need this lightweight fixed-size representation for fast local similarity indexing without an ML model.
def vector(s):
    """Fixed-size hashed word-frequency vector, not an embedding or TF-IDF."""
    # Allocate a 256-bucket float list initialized to zeros for feature hashing.
    v=[0.0]*256
    # Iterate over each unique word `w` and its frequency `c` in `s`.
    for w,c in Counter(words(s)).items():
        # Map word `w` deterministically to a bucket index (0..255) using the first 8 hex digits of its SHA-256 hash.
        i=int(hashlib.sha256(w.encode()).hexdigest()[:8],16)%256
        # Accumulate sublinear log-scaled term frequency (`1 + log(c)`) into the chosen bucket to dampen repeats.
        v[i]+=1+math.log(c)
    # Compute the L2 Euclidean norm of `v`, falling back to 1 when the vector is all zeros to prevent division by zero.
    norm=math.sqrt(sum(x*x for x in v)) or 1
    # Normalize every bucket by `norm`, format to 8 decimal places, and serialize as a JSON-style vector string.
    return '['+','.join(f'{x/norm:.8f}' for x in v)+']'

# Computes cosine similarity scores between `query` and each string in `candidates` using TF-IDF weights.
# We need this to rerank a small set of retrieved candidate prompts deterministically without external APIs.
def tfidf_scores(query, candidates):
    """Rerank small retrieved candidate set with shared-corpus TF-IDF cosine."""
    # Build word-frequency Counters for the query followed by all candidates, and record total document count `n`.
    docs=[Counter(words(x)) for x in [query]+candidates]; n=len(docs)
    # Calculate document frequency `df[w]` (how many documents contain word `w`) across the mini-corpus.
    df=Counter(w for d in docs for w in d)
    # Build smoothed TF-IDF weight dictionaries for every document: sublinear TF * smoothed IDF.
    vs=[{w:(1+math.log(c))*(1+math.log((n+1)/(df[w]+1))) for w,c in d.items()} for d in docs]
    # Precompute each document vector's L2 norm (defaulting to 1 if empty) for cosine normalization.
    norms=[math.sqrt(sum(x*x for x in v.values())) or 1 for v in vs]
    # Compute and return the cosine similarity between the query vector (`vs[0]`) and each candidate (`vs[1:]`).
    return [sum(x*v.get(w,0) for w,x in vs[0].items())/(norms[0]*norms[i]) for i,v in enumerate(vs[1:],1)]

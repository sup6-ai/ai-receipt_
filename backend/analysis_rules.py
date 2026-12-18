# Module-level docstring declaring that every helper here is deterministic and runs locally without AI models or network calls.
"""Deterministic helpers. No inference model or network access."""
# Import standard-library modules: hashlib (SHA-256 hashing), json (canonical serialization), math (ceil/log/sqrt), and re (regex tokenization).
import hashlib, json, math, re
# Import Counter to count word frequencies in text and document frequencies across candidate sets.
from collections import Counter



# Precompile a Unicode-aware regex matching words, apostrophes, and hyphens once at import time for fast reuse across tokenization calls.
WORDS = re.compile(r"[\w'-]+", re.UNICODE)

# Why we need it: Lexical hashing (`vector`) and TF-IDF scoring (`tfidf_scores`) both need consistent, case-insensitive word tokens without calling an external tokenizer.
# What it does: Converts the input string to lowercase and returns all matching word tokens in order.
def words(s):
    # Lowercase `s` for case-insensitive matching, then extract every regex-matched token into a list.
    return WORDS.findall(s.lower())



# Why we need it: Cache keys, prompt deduplication, session IDs, and tool-call identifiers need a deterministic, collision-resistant hash that ignores dict key order and whitespace.
# What it does: Serializes any JSON-compatible object into a canonical compact JSON string and returns its 64-character SHA-256 hex digest.
def fingerprint(obj):
    # Sort dict keys, keep non-ASCII characters unescaped, strip JSON whitespace with tight separators, encode to UTF-8 bytes, and compute the SHA-256 hex digest.
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode()).hexdigest()




# Why we need it: Compression checks and prompt budget guards need a fast, zero-dependency token count estimate without loading a model-specific tokenizer.
# What it does: Estimates token count using the ~4 UTF-8 bytes per token heuristic, returning 0 for empty or falsy strings.
def token_estimate(s):
    # Encode non-empty `s` to UTF-8 bytes, divide byte length by 4, and round up with `math.ceil`; return 0 if `s` is empty/falsy.
    return math.ceil(len(s.encode('utf-8'))/4) if s else 0




# Why we need it: Prevents blank, whitespace-only, or non-string inputs from being considered for prompt caching before consent and privacy checks run.
# What it does: Validates that `s` is a non-empty string and returns an eligibility flag paired with a human-readable reason.
def cache_eligibility(s):
    """Content-independent basic check, NOT a guarantee of context equivalence.

    Actual capture requires consent and a completed standalone tool-free turn.
    The user must review the previous answer before any reuse.
    """
    # Return `(True, 'Review required')` only if `s` is a `str` with non-whitespace content; otherwise reject with `(False, 'Empty prompt')`.
    return (True,'Review required') if isinstance(s,str) and s.strip() else (False,'Empty prompt')





# Why we need it: Repeated log lines or boilerplate inflate prompt length; this proposes a lossless annotation for long identical runs without dropping content.
# What it does: Collapses runs of 3 or more consecutive identical non-empty lines into one line plus a repeat-count marker, only if the result is shorter than the input.
def compress_runs(s):
    """Proposal only; count consecutive identical lines, never silently remove details."""
    # Split the input text into individual lines (removing line-ending characters) so adjacent lines can be compared.
    lines=s.splitlines()
    # Initialize the output list that will collect kept lines and collapsed run summaries.
    out=[]
    # Start scanning from the first line at index 0.
    i=0
    # Loop until every line in `lines` has been processed.
    while i<len(lines):
        # Set the lookahead index `j` to the line immediately following `i`.
        j=i+1
        # Advance `j` as long as it stays in bounds and the line at `j` matches the line at `i`.
        while j<len(lines) and lines[j]==lines[i]:
            # Move `j` forward by one line to measure the full length of the identical run.
            j+=1
        # If 3+ identical non-blank lines repeat, emit one line with `[identical consecutive lines: count]`; otherwise keep the original lines in `lines[i:j]` joined by newlines.
        out.append(lines[i]+f' [identical consecutive lines: {j-i}]' if j-i>=3 and lines[i].strip() else '\n'.join(lines[i:j]))
        # Jump `i` directly past the end of the processed run.
        i=j
    # Join all output chunks back together with newline separators.
    result='\n'.join(out)
    # Return the compressed text only when it is strictly shorter in characters than `s`; otherwise fall back to the original `s`.
    return result if len(result)<len(s) else s

# Why we need it: Provides a fast, deterministic 256-dimensional lexical fallback vector (feature-hashing trick) when no neural embedding model is available.
# What it does: Hashes each unique word's log-scaled frequency into 256 buckets, L2-normalizes the vector, and formats it as a JSON-style float array string.
def vector(s):
    """Fixed-size hashed word-frequency vector, not an embedding or TF-IDF."""
    # Allocate a fixed-size 256-element vector initialized to 0.0.
    v=[0.0]*256
    # Tokenize `s` into words, count each unique word's occurrences `c`, and iterate over `(word, count)` pairs.
    for w,c in Counter(words(s)).items():
        # Hash `w` with SHA-256 (deterministic across runs, unlike Python's salted `hash()`), take the first 8 hex digits as an int, and map modulo 256 to a bucket index `0..255`.
        i=int(hashlib.sha256(w.encode()).hexdigest()[:8],16)%256
        # Add sublinear log-dampened term frequency `1 + ln(c)` to bucket `i` (accumulating if multiple words collide in the same bucket).
        v[i]+=1+math.log(c)
    # Compute the Euclidean (L2) norm of `v`, falling back to `1` if the vector is all zeros to prevent division by zero.
    norm=math.sqrt(sum(x*x for x in v)) or 1
    # Divide each bucket value by `norm` to get unit length, format each float to 8 decimal places, and return the result wrapped in `[...]`.
    return '['+','.join(f'{x/norm:.8f}' for x in v)+']'

# Why we need it: Reranks a small set of retrieved candidate texts against a query locally using lexical TF-IDF cosine similarity without an inference model.
# What it does: Computes smoothed TF-IDF vectors across `[query] + candidates` and returns a list of cosine similarity scores aligned with `candidates`.
def tfidf_scores(query, candidates):
    """Rerank small retrieved candidate set with shared-corpus TF-IDF cosine."""
    # Tokenize the query (index 0) and every candidate (indices 1..N) into per-document word-frequency `Counter`s.
    docs=[Counter(words(x)) for x in [query]+candidates]
    # Store total document count (`1 + len(candidates)`) for the inverse document frequency (IDF) formula.
    n=len(docs)
    # Count document frequency `df[w]` (how many documents contain word `w` at least once, since iterating `Counter` `d` yields unique keys).
    df=Counter(w for d in docs for w in d)
    # Build sparse TF-IDF dict vectors for each document using log term frequency `(1 + ln(c))` times smoothed IDF `(1 + ln((n + 1) / (df[w] + 1)))`.
    vs=[{w:(1+math.log(c))*(1+math.log((n+1)/(df[w]+1))) for w,c in d.items()} for d in docs]
    # Compute the L2 norm for each sparse vector, defaulting to `1` for empty documents so division never fails.
    norms=[math.sqrt(sum(x*x for x in v.values())) or 1 for v in vs]
    # For each candidate vector `v` (`vs[1:]`), compute its dot product with the query vector `vs[0]` over shared words and divide by `norms[0] * norms[i]` to get cosine similarity.
    return [sum(x*v.get(w,0) for w,x in vs[0].items())/(norms[0]*norms[i]) for i,v in enumerate(vs[1:],1)]

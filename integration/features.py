# ==============================================================================
# File: integration/features.py
# Role in project: Local privacy-preserving feature extraction, secret
#                  redaction, and consent-gated matching metadata builder.
# Responsibilities:
#   1. Detect and redact sensitive credentials, API keys, private keys, and
#      email addresses (`SECRET`, `redact`) before any prompt feature is built.
#   2. Provide legacy whitespace/phrase normalization (`shorten`) for backward-
#      compatible cache normalization (separate from runtime Caveman).
#   3. Compute local telemetry metadata (`features`) containing token counts,
#      fingerprints, lexical or offline MiniLM-v2 embeddings, cache eligibility,
#      and heuristic context/attachment/output hints—never leaking raw prompts.
#   4. Optionally attach `semantic_text` (`matching_metadata`) only when
#      `matching_consent` is explicitly enabled and the prompt is non-sensitive.
# ==============================================================================
"""Local feature generation: no prompt text leaves this module in metadata."""
# Import standard regex, OS, JSON, and cryptographic randomness modules.
import re, os, json, secrets
# Import shared local analysis primitives: deterministic hashing, cache eligibility, whitespace compression, token count, and lexical vectorization.
from analysis_rules import fingerprint, cache_eligibility, compress_runs, token_estimate, vector
# Import `HOME` so offline semantic embedding models can be located under `<HOME>/embedding-model`.
from client import HOME
# Compiled regex matching common secrets (API keys/passwords/tokens, OpenAI `sk-`, GitHub `gh*_`, emails, PEM private keys) to keep sensitive prompts local.
SECRET=re.compile(r'(?i)(?:\b(?:api[_ -]?key|password|secret|token)\s*[:=]\s*[\w/+.-]{6,}|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9_]{16,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
# Normalize whitespace and a small set of verbose boilerplate phrases for legacy cache key normalization.
def shorten(prompt):
    # Legacy cache normalisation only. Runtime compression uses caveman_proposal().
    #  simplify wordings
    # Collapse repeated spaces/runs using `compress_runs` first.
    p = compress_runs(prompt)

    # Avoid changing quoted or structured content.
    # Only apply phrase replacements to single-line unstructured prose without quotes, backticks, or colons.
    if '\n' not in p and not any(x in p for x in ['"', '`', "'", ':']):
        # Define safe wordy-phrase-to-concise-phrase regex substitutions.
        replacements = [
            (r"\bin order to\b", "to"),
            (r"\bdue to the fact that\b", "because"),
            (r"\bat this point in time\b", "now"),
            (r"\bplease provide me with\b", "provide"),
            (r"\bfor the purpose of\b", "for"),
        ]
        # Apply each case-insensitive phrase substitution sequentially.
        for pattern, replacement in replacements:
            # Replace matches of the verbose phrase pattern with its shorter wording.
            p = re.sub(pattern, replacement, p, flags=re.I)

        # Strip common leading politeness prefixes like "could you please" or "please".
        p = re.sub(
            r'^\s*(?:could you please|can you please|please)\s+',
            '', p, flags=re.I
        )
        # Strip trailing politeness suffixes like "please" or "thank you" before optional punctuation.
        p = re.sub(
            r'\s+(?:please|thank you)\s*[.!]?\s*$',
            '', p, flags=re.I
        )

    # Return the shortened text only if it remains non-empty and strictly shorter than the original prompt.
    return p if p.strip() and len(p) < len(prompt) else prompt

# Replace any substring matching `SECRET` with `'[REDACTED]'` before local feature generation.
def redact(p): return SECRET.sub('[REDACTED]',p)
# Build the privacy-preserving metadata dictionary and optional compressed prompt string for a user prompt `p`.
def features(p,session,model=None,semantic=False,cache_hit=False,proposal=None):
    # Redact secrets first and record whether the prompt contained any sensitive material.
    clean=redact(p); sensitive=clean!=p
    # Actual compression never calls the legacy phrase matching function.
    # Use a provided Caveman `proposal` only if non-sensitive, non-empty, and strictly fewer estimated tokens; otherwise keep `clean`.
    compressed=clean if sensitive else (proposal if isinstance(proposal,str) and proposal.strip() and token_estimate(proposal)<token_estimate(p) else clean)
    # Initialize default embedding type and empty embedding vector (used if the prompt is sensitive).
    kind='none'; embedding=[]
    # Compute local vector representations only when the prompt contains no detected secrets.
    if not sensitive:
        # Start with the fast, dependency-free lexical-v1 vector produced by `analysis_rules.vector`.
        kind='lexical-v1'; embedding=json.loads(vector(clean))
        # Upgrade to dense local MiniLM-v2 embeddings if semantic mode is requested and the offline model is downloaded.
        if semantic:
            # Fail silently back to lexical-v1 if `sentence_transformers` is missing or loading fails.
            try:
                # Lazily import `SentenceTransformer` so baseline installs work without heavy ML dependencies.
                from sentence_transformers import SentenceTransformer
                # Point to the pre-downloaded offline model folder created by `download_embeddings.py`.
                model_dir=HOME/'embedding-model'
                # Load and run inference strictly with `local_files_only=True` so no network download is ever triggered at runtime.
                if model_dir.is_dir():
                    # Instantiate the local SentenceTransformer encoder from disk.
                    enc=SentenceTransformer(str(model_dir),local_files_only=True)
                    # Encode the clean prompt into an L2-normalized embedding list and tag it `'minilm-v2'`.
                    embedding=enc.encode(clean,normalize_embeddings=True).tolist();kind='minilm-v2'
            # Ignore semantic encoder errors and retain the `lexical-v1` fallback vector.
            except Exception: pass
    # A prompt is cache-eligible only if `cache_eligibility()` approves it and it contained no secrets.
    eligible=cache_eligibility(clean)[0] and not sensitive
    # Estimate original token count `n` and compressed token count `cn` (never claiming savings on sensitive prompts).
    n=token_estimate(p); cn=min(n,token_estimate(compressed)) if not sensitive else n
    # Assemble the metadata payload (using a random hash for sensitive prompts so they cannot be correlated) alongside `compressed`.
    return {'hash':secrets.token_hex(32) if sensitive else fingerprint(p),'embedding_kind':kind,'embedding':embedding,'tokens':n,'compressed_tokens':cn,'tier':'unknown','model':model,'cache_eligible':eligible,'cache_hit':bool(cache_hit and eligible),'sensitive':sensitive,'context_heavy':len(p)>1200 or bool(re.search(r'\b(previous|above|conversation|history|attached)\b',p,re.I)),'attachment_hint':bool(re.search(r'\b(attach\w*|document|pdf|file)\b',p,re.I)),'output_hint':len(p)>400 and not bool(re.search(r'\b(short|concise|words|lines|brief)\b',p,re.I)),'session':fingerprint(session)},compressed


# Attach opt-in `semantic_text` for server-side matching/sharing only when consented and non-sensitive.
def matching_metadata(meta,prompt,config):
    # Sharing and transient server-side inference are a separate opt-in from
    # local answer caching and Caveman compression.
    # Require explicit `matching_consent` and confirm the prompt was not flagged as sensitive.
    if config.get('matching_consent') and not meta['sensitive']:
        # Opt into server-side matching and strip client-side vectors since the server computes matching vectors transiently.
        meta.update(matching_consent=True,embedding_kind='none',embedding=[])
        # The server validates this resource limit too. Longer prompts still
        # participate in exact matching, without truncated semantic vectors.
        # Include `semantic_text` only up to the 100,000-character server resource limit.
        if len(prompt)<=100000:meta['semantic_text']=prompt
    # Return the possibly augmented metadata dictionary.
    return meta

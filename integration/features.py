"""Local feature generation: no prompt text leaves this module in metadata."""
import re, os, json, secrets, hashlib
from analysis_rules import fingerprint, cache_eligibility, compress_runs, token_estimate, vector
from client import HOME
SECRET=re.compile(r'(?i)(?:\b(?:api[_ -]?key|password|secret|token)\s*[:=]\s*[\w/+.-]{6,}|\bsk-[A-Za-z0-9_-]{12,}|\bgh[pousr]_[A-Za-z0-9_]{16,}|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)')
def shorten(prompt):
    # Legacy cache normalisation only. Runtime compression uses caveman_proposal().
    #  simplify wordings
    p = compress_runs(prompt)

    # Avoid changing quoted or structured content.
    if '\n' not in p and not any(x in p for x in ['"', '`', "'", ':']):
        replacements = [
            (r"\bin order to\b", "to"),
            (r"\bdue to the fact that\b", "because"),
            (r"\bat this point in time\b", "now"),
            (r"\bplease provide me with\b", "provide"),
            (r"\bfor the purpose of\b", "for"),
        ]
        for pattern, replacement in replacements:
            p = re.sub(pattern, replacement, p, flags=re.I)

        p = re.sub(
            r'^\s*(?:could you please|can you please|please)\s+',
            '', p, flags=re.I
        )
        p = re.sub(
            r'\s+(?:please|thank you)\s*[.!]?\s*$',
            '', p, flags=re.I
        )

    return p if p.strip() and len(p) < len(prompt) else prompt

def redact(p): return SECRET.sub('[REDACTED]',p)
def features(p,session,model=None,semantic=False,cache_hit=False,proposal=None):
    clean=redact(p); sensitive=clean!=p
    # Actual compression never calls the legacy phrase matching function.
    compressed=clean if sensitive else (proposal if isinstance(proposal,str) and proposal.strip() and token_estimate(proposal)<token_estimate(p) else clean)
    kind='none'; embedding=[]
    if not sensitive:
        kind='lexical-v1'; embedding=json.loads(vector(clean))
        if semantic:
            try:
                from sentence_transformers import SentenceTransformer
                model_dir=HOME/'embedding-model'
                if model_dir.is_dir():
                    enc=SentenceTransformer(str(model_dir),local_files_only=True)
                    embedding=enc.encode(clean,normalize_embeddings=True).tolist();kind='minilm-v2'
            except Exception: pass
    eligible=cache_eligibility(clean)[0] and not sensitive
    n=token_estimate(p); cn=min(n,token_estimate(compressed)) if not sensitive else n
    return {'hash':secrets.token_hex(32) if sensitive else fingerprint(p),'embedding_kind':kind,'embedding':embedding,'tokens':n,'compressed_tokens':cn,'tier':'unknown','model':model,'cache_eligible':eligible,'cache_hit':bool(cache_hit and eligible),'sensitive':sensitive,'context_heavy':len(p)>1200 or bool(re.search(r'\b(previous|above|conversation|history|attached)\b',p,re.I)),'attachment_hint':bool(re.search(r'\b(attach\w*|document|pdf|file)\b',p,re.I)),'output_hint':len(p)>400 and not bool(re.search(r'\b(short|concise|words|lines|brief)\b',p,re.I)),'session':hashlib.sha256(str(session).encode()).hexdigest()},compressed


def matching_metadata(meta,prompt,config):
    # Sharing and transient server-side inference are a separate opt-in from
    # local answer caching and Caveman compression.
    if config.get('matching_consent') and not meta['sensitive']:
        meta.update(matching_consent=True,embedding_kind='none',embedding=[])
        # The server validates this resource limit too. Longer prompts still
        # participate in exact matching, without truncated semantic vectors.
        if len(prompt)<=100000:meta['semantic_text']=prompt
    return meta


def request_model_guidance(meta, prompt, config):
    """Request prompt-only guidance without claiming full conversation context."""
    if (config.get('routing_consent') and 0 < len(prompt) <= 12000
            and not any(meta.get(k) for k in ('sensitive', 'context_heavy', 'attachment_hint',
                                             'cache_hit', 'semantic_cache_score'))):
        meta.update(routing_consent=True, routing_text=prompt, model_guidance=True)

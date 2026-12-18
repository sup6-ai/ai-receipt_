"""Deterministic helpers. No inference model or network access."""
import hashlib, json, math, re
from collections import Counter

WORDS = re.compile(r"[\w'-]+", re.UNICODE)

def words(s): return WORDS.findall(s.lower())
def fingerprint(obj): return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode()).hexdigest()
def token_estimate(s): return math.ceil(len(s.encode('utf-8'))/4) if s else 0

def cache_eligibility(s):
    """Content-independent basic check, NOT a guarantee of context equivalence.

    Actual capture requires consent and a completed standalone tool-free turn.
    The user must review the previous answer before any reuse.
    """
    return (True,'Review required') if isinstance(s,str) and s.strip() else (False,'Empty prompt')

def compress_runs(s):
    """Proposal only; count consecutive identical lines, never silently remove details."""
    lines=s.splitlines(); out=[]; i=0
    while i<len(lines):
        j=i+1
        while j<len(lines) and lines[j]==lines[i]: j+=1
        out.append(lines[i]+f' [identical consecutive lines: {j-i}]' if j-i>=3 and lines[i].strip() else '\n'.join(lines[i:j]))
        i=j
    result='\n'.join(out)
    return result if len(result)<len(s) else s

def vector(s):
    """Fixed-size hashed word-frequency vector, not an embedding or TF-IDF."""
    v=[0.0]*256
    for w,c in Counter(words(s)).items():
        i=int(hashlib.sha256(w.encode()).hexdigest()[:8],16)%256
        v[i]+=1+math.log(c)
    norm=math.sqrt(sum(x*x for x in v)) or 1
    return '['+','.join(f'{x/norm:.8f}' for x in v)+']'

def tfidf_scores(query, candidates):
    """Rerank small retrieved candidate set with shared-corpus TF-IDF cosine."""
    docs=[Counter(words(x)) for x in [query]+candidates]; n=len(docs)
    df=Counter(w for d in docs for w in d)
    vs=[{w:(1+math.log(c))*(1+math.log((n+1)/(df[w]+1))) for w,c in d.items()} for d in docs]
    norms=[math.sqrt(sum(x*x for x in v.values())) or 1 for v in vs]
    return [sum(x*v.get(w,0) for w,x in vs[0].items())/(norms[0]*norms[i]) for i,v in enumerate(vs[1:],1)]

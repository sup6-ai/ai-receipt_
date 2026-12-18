"""Native semantic fallback only. Exact matching is kept in shared_cache/hook."""
import math
import hashlib
from client import load, request
import shared_cache
from analysis_rules import fingerprint


def _scopes(prompt, cfg, event):
    # Existing one-time permission covers temporary server-side semantic text.
    # Exact private capture/reuse remains independent of this preference.
    if not cfg.get('matching_consent'):return dict(private=False,shared=False)
    return dict(private=shared_cache.private_eligible(prompt,cfg,event),
                shared=shared_cache.native_eligible(prompt,cfg,event))


def index(prompt,cfg,event,private,shared):
    # Never make a successful exact publication depend on the semantic endpoint.
    try:
        current=load()
        if not shared_cache.same_pairing(cfg,current):return 0
        scopes=_scopes(prompt,current,event)
        scopes['private'] &= bool(private); scopes['shared'] &= bool(shared)
        if not any(scopes.values()):return 0
        return request('/api/hooks/semantic/index',dict(prompt=prompt,consent=True,**scopes),current,timeout=8).get('indexed',0)
    except Exception:return 0


def lookup(prompt,cfg,event,platform="copilot"):
    try:
        current=load()
        if not shared_cache.same_pairing(cfg,current):return None
        scopes=_scopes(prompt,current,event)
        if not any(scopes.values()):return None
        r=request('/api/hooks/semantic/reuse',dict(prompt=prompt,consent=True,platform=platform,
                  model=event.get('model') if isinstance(event.get('model'), str) else None, session=hashlib.sha256(str(event.get('sessionId') or event.get('session_id') or event.get('conversation_id') or 'unknown').encode()).hexdigest(),**scopes),current,timeout=8)
        if not r.get('hit') or not isinstance(r.get('answer'),str) or not r['answer'].strip():return None
        if not isinstance(r.get('answer_id'),str) or not math.isfinite(r['score']) or not math.isfinite(r['expires']):return None
        return r
    except Exception:return None


def confirm(prompt,cfg,event,candidate):
    try:
        current=load()
        if not shared_cache.same_pairing(cfg,current):return False
        scopes=_scopes(prompt,current,event)
        if not any(scopes.values()):return False
        r=request('/api/hooks/semantic/accept',dict(answer_id=candidate['answer_id'],expires=candidate['expires'],consent=True,**scopes),current,timeout=5)
        return bool(r.get('hit') and r.get('answer')==candidate['answer'])
    except Exception:return False


def decision(cfg,candidate,accepted):
    # Record only the requested decision, never verified provider savings.
    try:
        current=load()
        if not shared_cache.same_pairing(cfg,current) or not candidate.get('finding_id'):return
        request('/api/decision',{'ids':[candidate['finding_id']],
                'decision':'accepted_block_requested' if accepted else 'rejected'},current,timeout=2)
    except Exception:pass

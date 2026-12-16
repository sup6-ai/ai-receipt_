# ==============================================================================
# File: integration/semantic_cache.py
# What this file does in our project:
#   Provides the optional server-assisted semantic fallback layer for native
#   editor hooks when exact local/shared cache matching does not hit.
# What it is responsible for:
#   1. Computing allowed private/shared semantic scopes gated on `matching_consent`
#      and `shared_cache` eligibility checks.
#   2. Indexing prompts (`/api/hooks/semantic/index`), looking up semantic
#      candidates (`/api/hooks/semantic/reuse`), and confirming accepted hits
#      (`/api/hooks/semantic/accept`).
#   3. Reporting requested block decisions (`/api/decision`) while failing open
#      on any error so core hook execution is never disrupted.
# ==============================================================================

"""Native semantic fallback only. Exact matching is kept in shared_cache/hook."""
# math provides isfinite() to validate numeric similarity scores and expiration timestamps.
import math
# load fetches fresh local pairing/consent config; request calls the AI Receipt backend API.
from client import load, request
# shared_cache supplies pairing-consistency checks and prompt eligibility rules.
import shared_cache
# fingerprint hashes session identifiers before sending them to the backend.
from analysis_rules import fingerprint


# Computes which semantic scopes (private and/or shared) are currently permitted for this prompt and event.
def _scopes(prompt, cfg, event):
    # Existing one-time permission covers temporary server-side semantic text.
    # Exact private capture/reuse remains independent of this preference.
    # Deny both semantic scopes immediately if the user has not granted matching_consent.
    if not cfg.get('matching_consent'):return dict(private=False,shared=False)
    # Delegate private and team-shared eligibility checks to shared_cache policies.
    return dict(private=shared_cache.private_eligible(prompt,cfg,event),
                shared=shared_cache.native_eligible(prompt,cfg,event))


# Indexes an eligible prompt into the semantic cache backend; returns count indexed (0 on skip/error).
def index(prompt,cfg,event,private,shared):
    # Never make a successful exact publication depend on the semantic endpoint.
    # Wrap the entire semantic index flow in try/except so failures never impact exact caching.
    try:
        # Reload current config from disk to respect any recent consent or pairing changes.
        current=load()
        # Abort if the local device pairing changed relative to the caller's config snapshot.
        if not shared_cache.same_pairing(cfg,current):return 0
        # Determine which semantic scopes pass consent and prompt eligibility rules.
        scopes=_scopes(prompt,current,event)
        # Restrict each scope to what the caller explicitly requested to index.
        scopes['private'] &= bool(private); scopes['shared'] &= bool(shared)
        # Skip the network call if neither private nor shared semantic indexing is enabled.
        if not any(scopes.values()):return 0
        # Send the semantic index request and return the number of indexed entries reported by the server.
        return request('/api/hooks/semantic/index',dict(prompt=prompt,consent=True,**scopes),current,timeout=8).get('indexed',0)
    # Swallow any network/runtime exception and return 0 so exact caching remains unaffected.
    except Exception:return 0


# Queries the semantic cache endpoint for a reusable answer matching `prompt`, returning the candidate dict or None.
def lookup(prompt,cfg,event):
    # Fail open (return None) if any config, network, or payload-validation check fails.
    try:
        # Reload current config to verify active pairing and up-to-date consent flags.
        current=load()
        # Ensure the active device pairing still matches the config passed into the hook.
        if not shared_cache.same_pairing(cfg,current):return None
        # Compute allowed semantic lookup scopes for this prompt and event.
        scopes=_scopes(prompt,current,event)
        # Return None immediately if no semantic scope is eligible.
        if not any(scopes.values()):return None
        # Query `/api/hooks/semantic/reuse` with a hashed session identifier and allowed scopes.
        r=request('/api/hooks/semantic/reuse',dict(prompt=prompt,consent=True,session=fingerprint(str(event.get('sessionId') or event.get('session_id') or 'unknown')),**scopes),current,timeout=8)
        # Validate that the server returned a hit with a non-empty string answer.
        if not r.get('hit') or not isinstance(r.get('answer'),str) or not r['answer'].strip():return None
        # Validate answer_id type and ensure score and expires are finite numbers (rejecting NaN/Inf).
        if not isinstance(r.get('answer_id'),str) or not math.isfinite(r['score']) or not math.isfinite(r['expires']):return None
        # Return the validated semantic cache candidate dictionary.
        return r
    # Return None on any exception so the caller falls back cleanly to normal prompt execution.
    except Exception:return None


# Confirms with the backend that a chosen semantic candidate is still valid and matches before serving it.
def confirm(prompt,cfg,event,candidate):
    # Fail closed to False on any error so an unverified candidate is not served.
    try:
        # Reload the current device configuration from disk.
        current=load()
        # Verify the device pairing has not changed since the hook started.
        if not shared_cache.same_pairing(cfg,current):return False
        # Re-check semantic scope eligibility for the prompt and event.
        scopes=_scopes(prompt,current,event)
        # Return False if neither private nor shared semantic reuse is allowed.
        if not any(scopes.values()):return False
        # Ask `/api/hooks/semantic/accept` to verify and lock in the candidate answer by ID and expiry.
        r=request('/api/hooks/semantic/accept',dict(answer_id=candidate['answer_id'],expires=candidate['expires'],consent=True,**scopes),current,timeout=5)
        # Confirm that the endpoint reported a hit and returned the exact same answer text.
        return bool(r.get('hit') and r.get('answer')==candidate['answer'])
    # Treat any network or key error as non-confirmation.
    except Exception:return False


# Sends the user's accept/reject decision for a semantic cache finding to `/api/decision`.
def decision(cfg,candidate,accepted):
    # Record only the requested decision, never verified provider savings.
    # Ignore any telemetry failure so decision logging never blocks hook completion.
    try:
        # Reload current configuration to ensure pairing consistency.
        current=load()
        # Skip reporting if pairing changed or the candidate has no associated finding_id.
        if not shared_cache.same_pairing(cfg,current) or not candidate.get('finding_id'):return
        # Record whether the user requested blocking/reusing the semantic match or rejected it.
        request('/api/decision',{'ids':[candidate['finding_id']],
                'decision':'accepted_block_requested' if accepted else 'rejected'},current,timeout=2)
    # Silently ignore errors since decision telemetry is best-effort.
    except Exception:pass

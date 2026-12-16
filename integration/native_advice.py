# ==============================================================================
# File: integration/native_advice.py
# What this file does in our project:
#   Implements the optional host-side prompt-review hook for native CLI tools
#   (Claude Code and Gemini CLI) before a prompt is submitted.
# What it is responsible for:
#   1. Checking whether the user enabled advice hooks for the current platform.
#   2. Generating a compressed/redacted prompt candidate and extracting safe
#      metadata/matching features.
#   3. Asking the AI Receipt backend (`/api/analyse`) for prompt findings and
#      showing the interactive review popup when actionable advice exists.
#   4. Reporting user decisions back to `/api/decision` and optionally blocking
#      the current turn so the user can paste the approved rewrite.
# ==============================================================================

"""Claude/Gemini optional prompt review. No automatic model switching or response caching.
If accepted, block current turn so the user can paste the reviewed rewrite.
"""
# Import `json` to read hook payloads from stdin and write hook responses to stdout,
# and `sys` to access CLI arguments (`sys.argv`) and standard input (`sys.stdin`).
import json,sys
# Import `load` (to read the device configuration) and `request` (to call backend APIs).
from client import load,request
# Import `features` (to extract safe prompt metadata/proposal) and `matching_metadata`
# (to attach prompt-matching fingerprints when enabled).
from features import features,matching_metadata
# Import `caveman_proposal` to compute local/server prompt compression candidates.
from compression_client import caveman_proposal
# Import `popup` to display the interactive prompt-review UI to the user.
from hook import popup

# Define `run(platform, payload, config=None)` to execute the prompt review workflow
# for a native agent hook (`claude` or `gemini`) and return the hook decision JSON.
def run(platform,payload,config=None):
    # Use the explicitly passed config (for testing/override) or load the saved device config.
    cfg=config or load()
    # Skip advice and return an empty hook response if the user did not enable advice
    # hooks for this specific platform.
    if platform not in cfg.get('portable_advice',[]):
        # Return an empty dict so the AI tool proceeds normally without interruption.
        return {}
    # Extract the prompt string from the incoming hook payload.
    p=payload.get('prompt')
    # Ignore non-string or blank prompts since there is nothing meaningful to review.
    if not isinstance(p,str) or not p.strip():
        # Return an empty dict to allow the tool turn to continue as-is.
        return {}
    # Generate a compressed prompt candidate and record which compression engines ran.
    candidate,engines=caveman_proposal(p,cfg)
    # Extract privacy-safe telemetry features and build the combined review proposal
    # tied to the current session ID.
    meta,proposal=features(p,str(payload.get('session_id','unknown')),proposal=candidate)
    # Enrich `meta` with organisation prompt-matching metadata if matching is permitted.
    matching_metadata(meta,p,cfg)
    # Tag the metadata with the platform name and explicitly mark caching disabled here
    # because native advice never switches models or reads/writes response caches.
    meta.update(platform=platform,cache_eligible=False,cache_hit=False)
    # Send the metadata to the backend analysis endpoint with an 8-second timeout.
    result=request('/api/analyse',meta,cfg,timeout=8)
    # Extract the list of findings returned by the backend (defaulting to empty list).
    items=result.get('findings',[])
    # Do not claim context completeness or a real cached answer from a bare prompt.
    # Filter findings down to only the prompt-advice categories supported in native review mode.
    offered=[i for i in items if i['kind'] in ('prompt_compression','redaction','exact_repetition','lexical_similarity','semantic_similarity')]
    # Keep a `prompt_compression` finding only when an engine actually ran and changed the prompt text.
    offered=[i for i in offered if i['kind']!='prompt_compression' or (engines and proposal!=p)]
    # If no actionable findings remain after filtering, exit quietly without showing a popup.
    if not offered:
        # Return an empty dict so the user's prompt proceeds immediately.
        return {}
    # Show the review popup with legacy UI mode, currency formatting, and a 35-second timeout.
    choice=popup(offered,p,proposal,legacy=True,currency=result.get('currency_inr'),timeout_ms=35000)
    # Determine whether the user accepted a rewrite/redaction and requested blocking the
    # original turn (only valid when the proposal actually differs from the original prompt).
    blocked=choice.get('status')=='accepted_block_requested' and choice.get('kind') in ('prompt_compression','redaction') and proposal!=p
    # Collect the IDs of findings matching the accepted kind when the user accepted an option.
    selected=[i['id'] for i in items if i['kind']==choice.get('kind') and choice.get('status','').startswith('accepted')]
    # Treat all remaining finding IDs as rejected so telemetry stays accurate.
    rejected=[i['id'] for i in items if i['id'] not in selected]
    # Loop over both accepted and rejected ID groups to report user decisions to the backend.
    for ids,decision in ((selected,'accepted_block_requested' if blocked else 'accepted_manual'),(rejected,'rejected')):
        # Only send a decision request when there is at least one ID in that group.
        if ids:
            # Wrap the telemetry report in try/except so a transient network failure never breaks the hook.
            try:
                # Post the decision list to `/api/decision` with a short 2-second timeout.
                request('/api/decision',{'ids':ids,'decision':decision},cfg,timeout=2)
            # Ignore decision-logging errors so the user's workflow is not disrupted.
            except Exception:
                # No action needed on failure; continue returning the hook outcome.
                pass
    # If the user accepted the rewrite and requested blocking, tell the host CLI to halt this turn.
    if blocked:
        # Explain to the user that the reviewed prompt was copied and can now be pasted.
        reason='AI Receipt: reviewed prompt copied. Paste it to submit the optimised request.'
        # Claude expects `decision: "block"`, whereas Gemini uses `decision: "deny"`.
        return {'decision':'block','reason':reason} if platform=='claude' else {'decision':'deny','reason':reason}
    # Otherwise allow the original prompt turn to proceed normally.
    return {}

# Run the CLI entry point when this file is executed directly as a script by a hook.
if __name__=='__main__':
    # Guard execution so unexpected errors never crash the host tool's hook pipeline.
    try:
        # Read the platform name from argv[1] and hook JSON from stdin, then print the JSON result.
        print(json.dumps(run(sys.argv[1],json.load(sys.stdin))))
    # Fall back to an empty JSON object if reading stdin or running review fails.
    except Exception:
        # Print `{}` so the host CLI receives valid JSON and does not stall.
        print('{}')

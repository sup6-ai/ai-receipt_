# ==============================================================================
# File: integration/sdk.py
# What this file does in our project:
#   Provides the public, provider-neutral Python SDK (`analyse_prompt`,
#   `record_decision`, and `execute`) for sanctioned integrations that want
#   AI Receipt cost analysis, prompt compression, model routing, team answer
#   reuse, and receipt recording around their own LLM provider calls.
# What it is responsible for:
#   1. Extracting privacy-preserving prompt features and optional compressed
#      proposals locally before calling `/api/analyse`.
#   2. Recording user accept/reject decisions via `/api/decision`.
#   3. Orchestrating optional team-answer reuse (`/api/sdk/reuse`), human
#      approval gates, single-shot provider invocation, and `/api/sdk/receipt`.
# ==============================================================================

"""Provider-neutral API client for sanctioned integrations.
Caller supplies actual selected model and discovered available model IDs. No provider inference is made here.
"""

# Import HTTP request helper and local pairing configuration loader.
from client import request, load
# Import local feature extraction (lengths, sensitivity flags) and semantic-matching metadata builder.
from features import features, matching_metadata
# Import the local prompt-compression proposal generator ("caveman" concise rewrite).
from compression_client import caveman_proposal


# Analyzes a prompt locally, requests optimization findings from `/api/analyse`, and returns (report, proposal).
def analyse_prompt(
    prompt,
    *,
    session,
    platform,
    model,
    available_models,
    complete_context=False,
    consent=False,
    config=None,
):
    # Use caller-supplied config if provided; otherwise load the persisted local device config.
    cfg = config or load()
    # Generate an optional compressed prompt candidate locally before feature extraction.
    candidate, _ = caveman_proposal(prompt, cfg)
    # Build privacy-safe prompt metadata and finalize any compression proposal.
    meta, proposal = features(
        prompt,
        session,
        model,
        cfg.get("semantic", False) and not cfg.get("matching_consent"),
        proposal=candidate,
    )
    # Attach local fingerprint/context metadata needed for cache/reuse matching.
    matching_metadata(meta, prompt, cfg)
    # Add platform, available models, and explicit routing consent/context flags to the payload.
    meta.update(
        platform=platform,
        available_model_ids=list(available_models),
        routing_consent=bool(consent and cfg.get("routing_consent")),
        routing_context_complete=bool(complete_context),
    )
    # Include raw prompt text for transient server-side routing only when all privacy, context, and size checks pass.
    if (
        meta["routing_consent"]
        and complete_context
        and not meta["sensitive"]
        and not meta["context_heavy"]
        and not meta["attachment_hint"]
        and len(prompt) <= 12000
    ):
        # Attach transient routing text when every safety and consent prerequisite is satisfied.
        meta["routing_text"] = prompt
    # Send the analysis payload to `/api/analyse` with an 8-second timeout and return both report and proposal.
    return request("/api/analyse", meta, cfg, timeout=8), proposal


# Records the user's decision (e.g., accepted_manual, rejected) for a list of finding IDs.
def record_decision(ids, decision, config=None):
    # Post the finding IDs and chosen status to `/api/decision` using the provided or loaded config.
    return request(
        "/api/decision", {"ids": ids, "decision": decision}, config or load()
    )


# Executes a full, human-approved prompt workflow with optional team-answer reuse, one provider call, and receipt logging.
def execute(
    prompt,
    *,
    provider,
    platform,
    model,
    available_models,
    session,
    config=None,
    context=None,
    allow_reuse=False,
    review_answer=None,
    approve=None,
    complete_context=False,
):
    """Execute one standalone text request. The caller owns credentials and provider selection."""
    # Import fingerprint hashing and secret-detection regex lazily to keep module startup minimal.
    from analysis_rules import fingerprint
    from features import SECRET

    # Resolve the active configuration dictionary.
    cfg = config or load()
    # Snapshot available_models into a concrete list for membership checks and API serialization.
    available = list(available_models)
    # Validate that the selected model is actually available and the prompt has non-whitespace content.
    if model not in available or not prompt.strip():
        # Reject invalid invocations before performing any network or provider calls.
        raise ValueError("Choose an available model and a nonempty prompt")
    # Check team-answer reuse only when reuse, full context, context key, matching consent, and no secrets all hold.
    if (
        allow_reuse
        and complete_context
        and context
        and cfg.get("matching_consent")
        and not SECRET.search(prompt)
    ):
        # Query `/api/sdk/reuse` using the prompt fingerprint and context tag (never uploading secrets).
        match = request(
            "/api/sdk/reuse",
            dict(fingerprint=fingerprint(prompt), context=context, consent=True),
            cfg,
        )
        # If a team-approved answer matched and the caller's review callback approves it, return without calling the provider.
        if match["hit"] and review_answer and review_answer(match["answer"]) is True:
            # Return the reused answer immediately with provider_called=False to avoid a paid request.
            return {
                "answer": match["answer"],
                "provider_called": False,
                "source": "approved_team_answer",
            }
    # Run pre-flight prompt analysis to discover compression or model-switch savings opportunities.
    report, short = analyse_prompt(
        prompt,
        session=session,
        platform=platform,
        model=model,
        available_models=available,
        complete_context=complete_context,
        consent=True,
        config=cfg,
    )
    # Initialize execution parameters with the caller's original model, prompt, and no finding applied.
    chosen = model
    text = prompt
    finding_id = None
    # Inspect returned findings in order and let the caller approve at most one optimization.
    for f in report["findings"]:
        # Skip findings when no approve callback exists or the finding is not compression/model_switch.
        if not approve or f["kind"] not in ("prompt_compression", "model_switch"):
            continue
        # Read the target model recommended by this finding.
        suggested = f["comparison"]["after"]["model"]
        # Ignore recommendations targeting a model not present in the caller's available list.
        if suggested not in available:
            continue
        # Use the compressed prompt for prompt_compression findings; keep the original prompt for model_switch.
        proposal = short if f["kind"] == "prompt_compression" else prompt
        # Ask the caller's approval callback; apply the first finding explicitly approved with True.
        if approve(f, proposal) is True:
            # Switch execution to the approved model and prompt text, and record the finding ID for attribution.
            chosen = suggested
            text = proposal
            finding_id = f["id"]
            break
    # No retry of inference on a telemetry or accounting failure.
    # Invoke the caller-supplied provider callback exactly once with the chosen model and text.
    response = provider(model=chosen, prompt=text)
    # Build the baseline return dictionary from the provider response before attempting receipt upload.
    result = {
        "answer": response["answer"],
        "provider_called": True,
        "model": response.get("model"),
        "receipt": None,
    }
    # Attempt to record usage telemetry as an AI Receipt; catch errors so the provider answer is never lost.
    try:
        # Copy only recognized token/request accounting fields present in the provider response.
        data = {
            k: response[k]
            for k in (
                "request_id",
                "model",
                "input_tokens",
                "output_tokens",
                "cached_tokens",
                "cache_write",
            )
            if k in response
        }
        # Tag the receipt payload with the integration platform name.
        data["platform"] = platform
        # Link the finding ID only if the provider actually ran on the model we selected.
        if chosen == response.get("model"):
            # Attach finding_id so savings/adoption attribution matches the executed model.
            data["finding_id"] = finding_id
        # Upload the receipt to `/api/sdk/receipt` and attach the server receipt object to result.
        result["receipt"] = request("/api/sdk/receipt", data, cfg, timeout=10)
    # If receipt recording fails, expose the error name and payload so the caller knows not to repeat the paid call.
    except Exception as exc:
        # Store the exception class name so callers can surface a clear telemetry warning.
        result["recording_error"] = type(exc).__name__
        # Include the unsent receipt payload so the caller can retry receipt upload later without re-calling the LLM.
        result["retry_receipt"] = data
    # Return the final execution dictionary containing the answer, provider status, and receipt metadata.
    return result

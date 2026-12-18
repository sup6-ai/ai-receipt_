"""Provider-neutral API client for sanctioned integrations.
Caller supplies actual selected model and discovered available model IDs. No provider inference is made here.
"""

from client import request, load
from features import features, matching_metadata
from compression_client import caveman_proposal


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
    cfg = config or load()
    candidate, _ = caveman_proposal(prompt, cfg)
    meta, proposal = features(
        prompt,
        session,
        model,
        cfg.get("semantic", False) and not cfg.get("matching_consent"),
        proposal=candidate,
    )
    matching_metadata(meta, prompt, cfg)
    meta.update(
        platform=platform,
        available_model_ids=list(available_models),
        routing_consent=bool(consent and cfg.get("routing_consent")),
        routing_context_complete=bool(complete_context),
    )
    if (
        meta["routing_consent"]
        and complete_context
        and not meta["sensitive"]
        and not meta["context_heavy"]
        and not meta["attachment_hint"]
        and len(prompt) <= 12000
    ):
        meta["routing_text"] = prompt
    return request("/api/analyse", meta, cfg, timeout=8), proposal


def record_decision(ids, decision, config=None):
    return request(
        "/api/decision", {"ids": ids, "decision": decision}, config or load()
    )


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
    from analysis_rules import fingerprint
    from features import SECRET

    cfg = config or load()
    available = list(available_models)
    if model not in available or not prompt.strip():
        raise ValueError("Choose an available model and a nonempty prompt")
    if (
        allow_reuse
        and complete_context
        and context
        and cfg.get("matching_consent")
        and not SECRET.search(prompt)
    ):
        match = request(
            "/api/sdk/reuse",
            dict(fingerprint=fingerprint(prompt), context=context, consent=True),
            cfg,
        )
        if match["hit"] and review_answer and review_answer(match["answer"]) is True:
            # Recheck authorisation after review, before returning the answer.
            try:
                confirmed = request('/api/sdk/reuse/accept',
                    dict(fingerprint=fingerprint(prompt), context=context, consent=True), cfg)
            except Exception:
                confirmed = {}
            if confirmed.get('hit') and confirmed.get('answer') == match['answer']:
                import hashlib
                from uuid import uuid4
                from analysis_rules import token_estimate
                request_id = uuid4().hex
                sid = hashlib.sha256(str(session).encode()).hexdigest()
                result = {"answer": confirmed['answer'], "provider_called": False, "source": "approved_team_answer"}
                decision = dict(request_id=request_id, platform=platform, model=model, kind='exact_response_cache',
                    decision='accepted_block_requested', tokens=token_estimate(prompt), proposed=0,
                    session=sid, expected_output=token_estimate(confirmed['answer']))
                try:
                    record = request('/api/hooks/local-decision', decision, cfg)
                    proof = dict(finding_id=record['id'], evidence_id=fingerprint(['sdk-reuse', request_id]),
                                 session=sid, basis='sdk_reuse')
                    result['retry_execution'] = proof
                    result['execution'] = request('/api/hooks/execution', proof, cfg)
                    result.pop('retry_execution', None)
                except Exception as exc:
                    # Accounting failure must not trigger a paid provider call.
                    result['recording_error'] = type(exc).__name__
                    result['retry_decision'] = decision
                return result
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
    chosen = model
    text = prompt
    finding_id = None
    for f in report["findings"]:
        if not approve or f["kind"] not in ("prompt_compression", "model_switch"):
            continue
        suggested = f["comparison"]["after"]["model"]
        if suggested not in available:
            continue
        proposal = short if f["kind"] == "prompt_compression" else prompt
        if approve(f, proposal) is True:
            chosen = suggested
            text = proposal
            finding_id = f["id"]
            try: record_decision([finding_id], 'accepted_manual', cfg)
            except Exception: pass
            break
        else:
            try: record_decision([f['id']], 'rejected', cfg)
            except Exception: pass
    # No retry of inference on a telemetry or accounting failure.
    response = provider(model=chosen, prompt=text)
    result = {
        "answer": response["answer"],
        "provider_called": True,
        "model": response.get("model"),
        "receipt": None,
    }
    try:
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
        data["platform"] = platform
        if chosen == response.get("model"):
            data["finding_id"] = finding_id
        result["receipt"] = request("/api/sdk/receipt", data, cfg, timeout=10)
    except Exception as exc:
        result["recording_error"] = type(exc).__name__
        result["retry_receipt"] = data
    return result

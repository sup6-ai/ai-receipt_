"""Central operator-managed catalogue and conservative routing policy.
Tier assignments and score cutoffs are operator-supplied, evaluated configuration.
"""
TIERS = {'small': 0, 'moderate': 1, 'strong': 2}

def select_model(meta, conf, score, revision):
    if score is None or not revision or not conf.get('routing_enabled'):
        return None
    platform = meta.get('platform')
    policy = conf.get('routing_policies', {}).get(platform)
    current = meta.get('model')
    catalogue = conf.get('model_catalogue', {}).get(platform, {})
    if not policy or not policy.get('evaluation_id') or policy.get('router_revision') != revision:
        return None
    if meta.get('sensitive') or meta.get('context_heavy') or meta.get('attachment_hint') or not meta.get('routing_context_complete'):
        return None
    available = set(meta.get('available_model_ids') or [])
    # No inferred availability or cross-platform substitutions.
    if not current or current not in catalogue or current not in available:
        return None
    required = 'small' if score < policy['small_max'] else 'moderate' if score < policy['moderate_max'] else 'strong'
    existing = catalogue[current]
    if existing.get('evaluation_id') != policy['evaluation_id'] or existing['billing'] != 'token' or TIERS[existing['tier']] <= TIERS[required]:
        return None
    rates = conf.get('rates', {})
    rate = rates.get(current) or rates.get(current.lower().split('@',1)[0])
    if not rate or not existing.get('context_limit'):
        return None
    # A catalogue entry must be specifically evaluated for this platform and policy.
    candidates = []
    for model in available & set(catalogue):
        spec = catalogue[model]; price = rates.get(model) or rates.get(model.lower().split('@',1)[0])
        if model == current or not price or spec['billing'] != 'token' or spec.get('evaluation_id') != policy['evaluation_id']:
            continue
        if not TIERS[required] <= TIERS[spec['tier']] < TIERS[existing['tier']]:
            continue
        if not set(existing['capabilities']).issubset(spec['capabilities']):
            continue
        if spec['context_limit'] < existing['context_limit']:
            continue
        if price['input'] >= rate['input'] or price['output'] > rate['output']:
            continue
        # Unknown output length: prefer lowest input rate, then output rate.
        candidates.append((price['input'], price['output'], model))
    if not candidates:
        return None
    return {'model': min(candidates)[2], 'tier': required, 'score': score, 'router_revision': revision, 'evaluation_id': policy['evaluation_id']}


def model_guidance(score):
    # Binary majority for strong wins versus all other outcomes, including ties.
    # Never use this heuristic for automatic routing or savings estimates.
    suggestion = "Prefer a stronger model" if score >= 0.5 else "Consider a lighter model"
    return {
        "kind": "model_guidance",
        "mode": "advisory",
        "reason": (f"{suggestion} for this prompt. RouteLLM BERT strong-model score {score:.3f}. "
                   "Experimental guidance based on the prompt alone. Choose manually in your app. "
                   "Your current model stays selected."),
    }


def guidance_models():
    import json
    from pathlib import Path
    try:
        data = json.loads(Path(__file__).with_name("routing_policy.json").read_text(encoding="utf-8"))
        choices = data.get("manual_guidance", {})
        return {platform: {level: names for level, names in tiers.items()
                           if isinstance(names, list) and all(isinstance(n, str) for n in names)}
                for platform, tiers in choices.items() if isinstance(tiers, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def guidance_comparison(score, platform, current, default, available, tokens, now, lookup):
    """Manual suggestions only. A listed model is not proof of access or billing."""
    from optimisation import compare
    item = model_guidance(score)
    before = current or default
    tier = "stronger" if score >= .5 else "lighter"
    # Codex catalogue descriptions identify Astra for complex work and Luna for easy tasks.
    choices = guidance_models().get(platform, {}).get(tier, [])
    candidate = next((m for m in choices if m in available and m != before), None)
    rates = {}
    for model in {before, candidate} - {None}:
        price = lookup(platform, model, now, tokens)
        if price:
            rates[model] = price
    def side(model):
        return dict(model=model, input=tokens, output=None)
    comparison = compare(side(before), side(candidate), {"rates": rates})
    comparison.update(guidance_tier=tier, configured_default=bool(default and not current),
                      bert_score=score)
    item["comparison"] = comparison
    item["reason"] = (f"RouteLLM BERT suggests a {tier} model for this prompt "
                      f"(score {score:.3f}). Experimental, based on prompt text alone.")
    return item

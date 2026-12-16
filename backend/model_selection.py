# Module for selecting a cheaper, policy-validated alternative model from the operator's platform catalogue given a RouteLLM difficulty score.
"""Central operator-managed catalogue and conservative routing policy.
Tier assignments and score cutoffs are operator-supplied, evaluated configuration.
"""
# Map symbolic capability tier names to ordinal integers so tiers can be compared numerically for downgrade eligibility.
TIERS = {'small': 0, 'moderate': 1, 'strong': 2}

# Why we need it: Recommends a lower-cost model only when platform policy, router revision, prompt safety/context flags, capability parity, and token rates all hold.
# What it does: Evaluates the current model against the platform policy and returns the cheapest qualifying candidate metadata dict, or `None` if no safe downgrade exists.
def select_model(meta, conf, score, revision):
    # Abort routing if no router score was produced, the router revision is missing, or global routing is disabled in config.
    if score is None or not revision or not conf.get('routing_enabled'):
        # Return `None` so no model-switch suggestion is generated.
        return None
    # Extract the target platform key from request metadata to isolate policy and catalogue lookups to that platform.
    platform = meta.get('platform')
    # Look up the operator-configured routing policy for this platform.
    policy = conf.get('routing_policies', {}).get(platform)
    # Read the model ID currently selected by the user/tool.
    current = meta.get('model')
    # Load the operator-evaluated model catalogue scoped to this platform.
    catalogue = conf.get('model_catalogue', {}).get(platform, {})
    # Require an active policy with an evaluation ID matching the loaded router's exact revision receipt.
    if not policy or not policy.get('evaluation_id') or policy.get('router_revision') != revision:
        # Refuse routing when policy evaluation provenance is missing or stale.
        return None
    # Disqualify prompts flagged as sensitive, context-heavy, referencing attachments, or lacking complete routing context.
    if meta.get('sensitive') or meta.get('context_heavy') or meta.get('attachment_hint') or not meta.get('routing_context_complete'):
        # Return `None` to avoid downgrading complex, private, or incomplete prompts.
        return None
    # Collect the set of model IDs explicitly reported as available on the client/platform session.
    available = set(meta.get('available_model_ids') or [])
    # No inferred availability or cross-platform substitutions.
    # Require the current model to exist in both the platform catalogue and the session's explicitly available models.
    if not current or current not in catalogue or current not in available:
        # Stop if we cannot verify the baseline model's specs and availability.
        return None
    # Map the RouteLLM score into the minimum required capability tier using the policy's configured cutoffs.
    required = 'small' if score < policy['small_max'] else 'moderate' if score < policy['moderate_max'] else 'strong'
    # Retrieve the catalogue specification for the currently selected model.
    existing = catalogue[current]
    # Ensure the current model was evaluated under this policy, uses per-token billing, and sits strictly above the required tier.
    if existing.get('evaluation_id') != policy['evaluation_id'] or existing['billing'] != 'token' or TIERS[existing['tier']] <= TIERS[required]:
        # Skip routing when the current model is already at or below the required tier or lacks token-billed evaluation parity.
        return None
    # Read the effective rate table from configuration for cost comparison.
    rates = conf.get('rates', {})
    # Look up the current model's rate by exact ID first, falling back to the base name before `@` (version/variant tag).
    rate = rates.get(current) or rates.get(current.lower().split('@',1)[0])
    # Require both a known rate and a positive context limit on the current model before comparing candidates.
    if not rate or not existing.get('context_limit'):
        # Abort because cost savings and context parity cannot be verified without baseline rate and context limit.
        return None
    # A catalogue entry must be specifically evaluated for this platform and policy.
    # Initialize the list of `(input_rate, output_rate, model_id)` tuples for qualifying downgrade candidates.
    candidates = []
    # Iterate only over models that are both explicitly available in this session and present in the platform catalogue.
    for model in available & set(catalogue):
        # Fetch the candidate model's catalogue entry (capabilities, tier, billing, context limit, evaluation ID).
        spec = catalogue[model]
        # Look up the candidate model's pricing using exact ID first, then normalized base name before `@`.
        price = rates.get(model) or rates.get(model.lower().split('@',1)[0])
        # Skip the current model, unpriced models, non-token-billed models, and entries not evaluated under the active policy.
        if model == current or not price or spec['billing'] != 'token' or spec.get('evaluation_id') != policy['evaluation_id']:
            # Move on to the next candidate model.
            continue
        # Require the candidate's tier to satisfy the prompt's required tier while still being strictly lower than the current model's tier.
        if not TIERS[required] <= TIERS[spec['tier']] < TIERS[existing['tier']]:
            # Skip models that are either too weak for the prompt or not an actual tier downgrade.
            continue
        # Verify the candidate supports every capability required/offered by the current model.
        if not set(existing['capabilities']).issubset(spec['capabilities']):
            # Reject candidates missing any capability of the baseline model.
            continue
        # Ensure the candidate's context window is at least as large as the current model's context window.
        if spec['context_limit'] < existing['context_limit']:
            # Reject candidates with a smaller context window to avoid truncation regressions.
            continue
        # Require strictly cheaper input token cost and non-higher output token cost than the current model.
        if price['input'] >= rate['input'] or price['output'] > rate['output']:
            # Skip candidates that do not guarantee lower input pricing without output rate regression.
            continue
        # Unknown output length: prefer lowest input rate, then output rate.
        # Record the candidate with input rate and output rate as sort keys for deterministic min-cost selection.
        candidates.append((price['input'], price['output'], model))
    # Return `None` if no model satisfied every policy, capability, context, and cost constraint.
    if not candidates:
        # No safe, cheaper alternative exists for this request.
        return None
    # Select the lowest-rate candidate via tuple ordering `(input, output, model)` and return full routing provenance.
    return {'model': min(candidates)[2], 'tier': required, 'score': score, 'router_revision': revision, 'evaluation_id': policy['evaluation_id']}

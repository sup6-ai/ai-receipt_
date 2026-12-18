# Module for computing conservative before/after token, cost, and carbon comparisons, vector cosine similarity, and user-facing optimisation recommendations from prompt metadata.
"""Metadata-only recommendation calculations; estimates are never booked as realised savings."""
# Import math for square root calculation in L2 vector norms inside `cosine`.
import math

# Why we need it: Quantifies potential token, USD, and CO2e differences between a baseline prompt configuration and a proposed optimisation without pretending estimates are realised savings.
# What it does: Computes USD cost and CO2e grams for `before` and `after` scenarios using configured rates and energy/grid factors, returning deltas and percentage savings.
def compare(before, after, settings):
    # Input estimates only; output is null if not defensible. Rates in USD / million tokens.
    # Extract the model rate mapping (USD per 1M tokens) from settings, defaulting to empty if unavailable.
    rates=settings.get('rates',{})
    # Why we need it: Converts a scenario's token counts and model ID into an estimated USD cost.
    # What it does: Looks up the model's rate (exact or base name before `@`) and multiplies input/output tokens by per-million rates.
    def money(x):
        # Resolve the model's rate dict by exact ID first, falling back to the lowercased base name before `@`.
        rate=rates.get(x.get('model')) or rates.get((x.get('model') or '').lower().split('@',1)[0])
        # Return `None` if no rate exists for the model or the input token count is missing.
        if rate is None or x.get('input') is None:
            # Cannot compute a defensible monetary estimate without both rate and input tokens.
            return None
        # Compute input-only cost when output token count is unknown/omitted.
        if x.get('output') is None:
            # Scale input tokens by the per-million input rate.
            return x['input']*rate['input']/1e6
        # Compute combined input + output cost when both token counts are present.
        return (x['input']*rate['input']+x['output']*rate['output'])/1e6
    # Why we need it: Converts token volume into estimated carbon emissions in grams of CO2e using configured energy and grid intensity settings.
    # What it does: Multiplies total tokens by `kwh_per_million_tokens` and `kg_co2_per_kwh` (converted to grams via `/1000`).
    def carbon(x):
        # Read configured energy intensity (kWh per 1M tokens) from settings.
        energy=settings.get('kwh_per_million_tokens')
        # Read configured carbon intensity (kg CO2 per kWh) from settings.
        grid=settings.get('kg_co2_per_kwh')
        # Return `None` if either emission factor or input token count is unavailable.
        if energy is None or grid is None or x.get('input') is None:
            # Skip carbon calculation when energy or grid configuration is incomplete.
            return None
        # Convert `(tokens / 1e6) * kwh_per_M * kg_per_kwh * 1000 g/kg` (simplified to `/1000`) into grams of CO2e.
        return (x['input']+(x.get('output') or 0))*energy*grid/1000
    # Why we need it: Computes clean floating-point savings (`before - after`) without binary floating-point noise while propagating `None`.
    # What it does: Subtracts `b` from `a` rounded to 10 decimal places if both operands are non-null, otherwise returns `None`.
    def delta(a,b):
        # Guard against missing estimates on either side before rounding the difference.
        return round(a-b,10) if a is not None and b is not None else None
    # Compute estimated USD costs for the baseline (`b`) and proposed (`a`) scenarios.
    b,a=money(before),money(after)
    # Compute estimated CO2e grams for the baseline (`bc`) and proposed (`ac`) scenarios.
    bc,ac=carbon(before),carbon(after)
    # Extract baseline and proposed input token counts for token-savings calculation.
    bt,at=before.get('input'),after.get('input')
    # Return full comparison payload; suppress CO2 delta across different models since per-model energy factors are not modeled separately.
    return {'before':{**before,'usd':b,'co2_g':bc},'after':{**after,'usd':a,'co2_g':ac},'potential_input_tokens_saved':delta(bt,at),'potential_usd_saved':delta(b,a),'potential_co2_g_saved':delta(bc,ac) if before.get('model')==after.get('model') else None,'potential_cost_percent':round(100*(b-a)/b,2) if b and a is not None else None,'basis':'Prompt input only; not an invoice or total request prediction'}

# Why we need it: Measures similarity between two equal-length embedding or feature vectors for prompt/cache matching.
# What it does: Computes the cosine similarity `(a · b) / (||a|| * ||b||)`, returning `0.0` for empty, mismatched-length, or zero-norm vectors.
def cosine(a,b):
    # Return `0.0` immediately when vectors differ in dimensionality or are empty.
    if len(a)!=len(b) or not a:
        # Avoid invalid dot products across mismatched or empty vectors.
        return 0.0
    # Compute the Euclidean (L2) norm of vector `a`.
    na=math.sqrt(sum(x*x for x in a))
    # Compute the Euclidean (L2) norm of vector `b`.
    nb=math.sqrt(sum(x*x for x in b))
    # Divide the dot product by `na * nb` when both vectors have non-zero magnitude; otherwise return `0.0`.
    return sum(x*y for x,y in zip(a,b))/(na*nb) if na and nb else 0.0

# Why we need it: Builds the ordered list of actionable, metadata-derived optimisation suggestions shown to the user for a given prompt check.
# What it does: Inspects prompt repetition, similarity, local cache hits, compression, sensitivity, routing, context/attachment/output hints, and budget state to emit structured recommendations.
def recommendations(meta, exact, similarity, settings, budget_exceeded=False):
    # Read the prompt's estimated input token count as the comparison baseline.
    n=meta['tokens']
    # Read the current model identifier from metadata if available.
    m=meta.get('model')
    # Construct the baseline scenario dictionary (output is `None` because completion length is unknown pre-flight).
    base={'model':m,'input':n,'output':None}
    # Initialize the list of recommendation dicts to return.
    out=[]
    # Why we need it: Standardizes creating a recommendation entry and optionally attaching a before/after `compare()` breakdown.
    # What it does: Builds a dict with `kind`, `reason`, and `mode`, runs `compare` when `after` is supplied, and appends it to `out`.
    def add(kind,reason,after=None,mode='advisory'):
        # Create the base recommendation record with its category, explanation, and interaction mode.
        item={'kind':kind,'reason':reason,'mode':mode}
        # Attach a quantitative before/after cost, token, and carbon comparison when a target scenario is provided.
        if after is not None:
            # Compute the comparison against the baseline scenario using current settings.
            item['comparison']=compare(base,after,settings)
        # Append the completed recommendation to the output list.
        out.append(item)
    # Warn if an identical prompt was previously recorded, reminding the user to verify freshness and context.
    if exact:
        # Emit an advisory exact-repetition notice without claiming automatic savings.
        add('exact_repetition','An identical prompt was seen before. Check the earlier answer; context and freshness may differ.')
    # Otherwise, if a non-exact similarity score crossed threshold, note either MiniLM semantic or lexical similarity.
    elif similarity is not None:
        # Distinguish neural MiniLM-v2 similarity from lexical fallback similarity in the recommendation kind.
        add('semantic_similarity' if meta['embedding_kind']=='minilm-v2' else 'lexical_similarity',f'Previous prompt similarity: {similarity:.2f}. Review before reuse; similarity is not answer equivalence.')
    # Recommend manual local reuse with 0 input tokens when an eligible exact local response cache entry exists.
    if meta.get('cache_hit') and meta.get('cache_eligible'):
        # Attach a zero-token `after` scenario under `manual_local_reuse` mode.
        add('exact_response_cache','An opted-in, local, unexpired response is available. Reuse only if still appropriate.',{'model':m,'input':0,'output':None},'manual_local_reuse')
    # When no exact cache hit occurred, surface an eligible semantic cache match for manual user review only.
    if meta.get('semantic_cache_score') is not None and meta.get('cache_eligible') and not meta.get('cache_hit'):
        # Attach a zero-token `after` scenario while explicitly warning against blind automatic reuse.
        add('semantic_response_cache',f'An approved local answer has semantic similarity {meta["semantic_cache_score"]:.2f}. Review its relevance; never automatically reuse it.',{'model':m,'input':0,'output':None},'manual_local_reuse')
    # Suggest prompt compression only when the proposed compressed version actually reduces token count.
    if meta.get('compressed_tokens',n)<n:
        # Attach the reduced token count comparison under `manual_resubmit` mode.
        add('prompt_compression','A shorter prompt is available; review its meaning before sending.',{'model':m,'input':meta['compressed_tokens'],'output':None},'manual_resubmit')
    # Alert the user to inspect and redact locally when potential credentials or personal data were flagged.
    if meta.get('sensitive'):
        # Add an advisory redaction warning.
        add('redaction','Possible credential or personal data detected. Review and redact locally before sending.')
    # Retrieve any conservative RouteLLM model-switch recommendation from metadata.
    route=meta.get('route_recommendation')
    # Suggest switching models manually if RouteLLM selected a valid lower-cost tier.
    if route:
        # Add the model-switch recommendation with a comparison priced against the suggested model at the same input token count.
        add('model_switch',f"RouteLLM suggests {route['tier']} capability. Select {route['model']} manually in the current tool; quality and savings are estimates.",{'model':route['model'],'input':n,'output':None},'manual_model_selection')
        # Attach the full routing provenance metadata (`tier`, `score`, `router_revision`, `evaluation_id`) onto the comparison object.
        out[-1]['comparison']['routing']=route
    # Advise reviewing history or context size when the prompt is flagged as context-heavy.
    if meta.get('context_heavy'):
        # Add an advisory context-optimisation recommendation.
        add('context_optimisation','Prompt references context or is long; review unnecessary history or attachments. Do not remove needed context.')
    # Advise verifying whether all referenced attachments are necessary without inspecting their contents.
    if meta.get('attachment_hint'):
        # Add an advisory attachment-optimisation recommendation.
        add('attachment_optimisation','Review whether all referenced attachments are required. Attachment contents are not inspected.')
    # Suggest bounding output length when the prompt carries an output-verbosity hint.
    if meta.get('output_hint'):
        # Add an advisory output-optimisation recommendation noting output savings are unpredictable.
        add('output_optimisation','Consider specifying an appropriate output length. Output savings cannot be predicted reliably.')
    # Warn the user when the configured monthly consumption budget has already been reached or exceeded.
    if budget_exceeded:
        # Add an advisory budget-optimisation recommendation.
        add('budget_optimisation','The configured monthly consumption budget has been reached. Consider a lower-cost model or deferring nonessential work.')
    # Return all accumulated recommendations in display priority order.
    return out

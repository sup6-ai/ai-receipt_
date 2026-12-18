"""Metadata-only recommendation calculations; estimates are never booked as realised savings."""
import math

def prompt_comparison(platform, model, tokens, proposed, timestamp, settings, target=None, expected_output=None):
    """Resolve both input tiers independently at a single review timestamp."""
    from price import resolve_price
    before = dict(model=model, input=tokens, output=expected_output)
    after = dict(model=target or model, input=proposed, output=0 if proposed == 0 and expected_output is not None else expected_output)
    prices = []
    def rate(side):
        if not side["model"]:
            return None
        price = resolve_price(platform, side["model"], timestamp, side["input"])
        if price:
            rates = price.get("rates") or {}
            for key in ("input", "output") if side.get("output") is not None else ("input",):
                v = rates.get(key)
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                    return None
            prices.append({**{k: price.get(k) for k in ("kind", "source", "snapshot", "model")},
                           "rates_usd_per_million": dict(rates), "input_tokens_for_tier": side["input"]})
            return rates
        return None
    result = compare(before, after, settings, rate)
    result["platform"] = platform
    if result["potential_usd_saved"] is None:
        result["unpriced_reason"] = "Model unavailable" if not model else "Rate unavailable"
    result["price_references"] = prices
    result["basis"] = ("Estimated prompt input and cached-answer output length at reference rates; not provider billing."
                       if expected_output is not None else "Estimated prompt input at reference rates. Output and provider billing excluded.")
    if any(p.get("kind") == "current_public_reference" for p in prices):
        result["basis"] += " Current public reference rates, not historical invoice rates."
    return result


def compare(before, after, settings, resolver=None):
    # Input estimates only; output is null if not defensible. Rates in USD / million tokens.
    rates=settings.get('rates',{})
    def money(x):
        if resolver and x['input'] == 0 and not x.get('output'):
            return 0.0
        rate = resolver(x) if resolver else rates.get(x.get('model')) or rates.get((x.get('model') or '').lower().split('@',1)[0])
        if rate is None or x.get('input') is None: return None
        if x.get('output') is None: return x['input']*rate['input']/1e6
        return (x['input']*rate['input']+x['output']*rate['output'])/1e6 if rate.get('output') is not None else None
    def carbon(x):
        energy=settings.get('kwh_per_million_tokens'); grid=settings.get('kg_co2_per_kwh')
        if energy is None or grid is None or x.get('input') is None: return None
        return (x['input']+(x.get('output') or 0))*energy*grid/1000
    def delta(a,b): return round(a-b,10) if a is not None and b is not None else None
    b,a=money(before),money(after); bc,ac=carbon(before),carbon(after)
    bt,at=before.get('input'),after.get('input')
    return {'before':{**before,'usd':b,'co2_g':bc},'after':{**after,'usd':a,'co2_g':ac},'potential_input_tokens_saved':delta(bt,at),'potential_usd_saved':delta(b,a),'potential_co2_g_saved':delta(bc,ac) if before.get('model')==after.get('model') else None,'potential_cost_percent':round(100*(b-a)/b,2) if b and a is not None else None,'basis':'Prompt input only; not an invoice or total request prediction'}

def cosine(a,b):
    if len(a)!=len(b) or not a: return 0.0
    na=math.sqrt(sum(x*x for x in a)); nb=math.sqrt(sum(x*x for x in b))
    return sum(x*y for x,y in zip(a,b))/(na*nb) if na and nb else 0.0

def recommendations(meta, exact, similarity, settings, budget_exceeded=False):
    n=meta['tokens']; m=meta.get('model'); base={'model':m,'input':n,'output':None}
    out=[]
    def add(kind,reason,after=None,mode='advisory'):
        item={'kind':kind,'reason':reason,'mode':mode}
        if after is not None:
            if 'review_time' in settings and kind != 'model_switch':
                item['comparison'] = prompt_comparison(meta['platform'], m, n, after['input'],
                                                       settings['review_time'], settings, after['model'])
            else:
                item['comparison'] = compare(base, after, settings)
        out.append(item)
    if exact:
        add('exact_repetition','An identical prompt was seen before. Check the earlier answer; context and freshness may differ.')
    elif similarity is not None:
        add('semantic_similarity' if meta['embedding_kind']=='minilm-v2' else 'lexical_similarity',f'Previous prompt similarity: {similarity:.2f}. Review before reuse; similarity is not answer equivalence.')
    if meta.get('cache_hit') and meta.get('cache_eligible'):
        add('exact_response_cache','An opted-in, local, unexpired response is available. Reuse only if still appropriate.',{'model':m,'input':0,'output':None},'manual_local_reuse')
    if meta.get('semantic_cache_score') is not None and meta.get('cache_eligible') and not meta.get('cache_hit'):
        add('semantic_response_cache',f'An approved local answer has semantic similarity {meta["semantic_cache_score"]:.2f}. Review its relevance; never automatically reuse it.',{'model':m,'input':0,'output':None},'manual_local_reuse')
    if meta.get('compressed_tokens',n)<n:
        add('prompt_compression','A shorter prompt is available; review its meaning before sending.',{'model':m,'input':meta['compressed_tokens'],'output':None},'manual_resubmit')
    if meta.get('sensitive'): add('redaction','Possible credential or personal data detected. Review and redact locally before sending.')
    route=meta.get('route_recommendation')
    if route:
        add('model_switch',f"RouteLLM suggests {route['tier']} capability. Select {route['model']} manually in the current tool; quality and savings are estimates.",{'model':route['model'],'input':n,'output':None},'manual_model_selection')
        out[-1]['comparison']['routing']=route
    if meta.get('context_heavy'): add('context_optimisation','Prompt references context or is long; review unnecessary history or attachments. Do not remove needed context.')
    if meta.get('attachment_hint'): add('attachment_optimisation','Review whether all referenced attachments are required. Attachment contents are not inspected.')
    if meta.get('output_hint'): add('output_optimisation','Consider specifying an appropriate output length. Output savings cannot be predicted reliably.')
    if budget_exceeded: add('budget_optimisation','The configured monthly consumption budget has been reached. Consider a lower-cost model or deferring nonessential work.')
    return out

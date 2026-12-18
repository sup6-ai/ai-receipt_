"""Recover eligible missing values only. Bounded transactions; never overwrite priced receipts."""
import argparse
import hashlib
import math
import os
import logging
from sqlalchemy import select,update,or_,and_
from store import engine,events
from price import estimate_usage_cost
from environment import proxy,BASIS

def backfill_batch(last='',limit=500,include_carbon=False):
    n=0
    from store import findings
    from execution import estimate_receipt_delta
    with engine.begin() as c:
        unresolved_execution = and_(events.c.id.like('sdk-%'),
            events.c.details['finding'].as_string().is_not(None),
            events.c.details['estimate_delta_usd'].as_float().is_(None))
        condition=or_(events.c.estimated_usd.is_(None), unresolved_execution)
        if include_carbon:condition=or_(condition,events.c.co2_g.is_(None))
        query=select(events).where(events.c.kind=='inference',condition,events.c.id>last).order_by(events.c.id).limit(limit)
        if c.dialect.name == 'postgresql': query=query.with_for_update(skip_locked=True)
        rows=c.execute(query).mappings().all()
        for row in rows:
            last=row['id']; values={};details=dict(row['details'] or {})
            if row['estimated_usd'] is None and (p:=estimate_usage_cost(dict(row)|{'details':details},refresh_missing=False)) is not None: values['estimated_usd']=p
            if include_carbon and row['co2_g'] is None:
                e,g=proxy(row)
                if g is not None:values.update(energy_kwh=e,co2_g=g*1000);details['environment_basis']=BASIS
            finding_id=details.get('finding')
            if row['id'].startswith('sdk-') and finding_id and details.get('estimate_delta_usd') is None:
                f=c.execute(select(findings).where(findings.c.id==finding_id,
                    findings.c.org_id==row['org_id'],findings.c.user_id==row['user_id'],
                    findings.c.status=='accepted_executed')).mappings().first()
                if f:
                    # Re-evaluate both sides at the same applicable rate snapshot.
                    current=estimate_usage_cost(dict(row,details={}),False)
                    delta=estimate_receipt_delta(row,f,current)
                    if delta is not None:
                        details['estimate_delta_usd']=delta
                        c.execute(update(findings).where(findings.c.id==finding_id).values(
                            comparison={**(f['comparison'] or {}),'execution_basis':'sdk_provider_receipt','execution_estimated_usd':delta}))
                        values['details']=details
            if values:
                stmt=update(events).where(events.c.id==last)
                if 'estimated_usd' in values:stmt=stmt.where(events.c.estimated_usd.is_(None))
                values['details']=details
                n+=c.execute(stmt.values(**values)).rowcount
    return (last if len(rows)==limit else ''),n


# Only comparisons with measured or estimated before/after token counts are
# eligible. Metadata-only advice does not establish avoidable monetary usage.
TOKEN_KINDS = ("prompt_compression", "exact_response_cache", "semantic_response_cache")
MODEL_KINDS = ("model_switch", "model_guidance")
PRICEABLE_KINDS = TOKEN_KINDS + MODEL_KINDS
UNKNOWN_SESSIONS = {hashlib.sha256(b'unknown').hexdigest(), hashlib.sha256(b'"unknown"').hexdigest()}


def platform_key(source):
    from price import normalize_source
    return normalize_source(source).removesuffix('-hook').removesuffix('-otel').removesuffix('-local-log').removesuffix('-sdk').removesuffix('-cli')


def session_candidates(c, row):
    if not row.get("session") or row["session"] in UNKNOWN_SESSIONS:
        return []
    return c.execute(select(events.c.source, events.c.model, events.c.kind).distinct().where(
        events.c.org_id == row["org_id"], events.c.user_id == row["user_id"],
        events.c.kind.in_(("inference", "prompt")), or_(events.c.session == row["session"],
        events.c.details["hook_session_hash"].as_string() == row["session"])
    )).all()


def valid_side(side):
    def tokens(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 2_000_000 and v == int(v)
    return isinstance(side, dict) and tokens(side.get("input")) and (side.get("output") is None or tokens(side["output"]))


def benchmark_comparison(c, row, original, platform, before, after):
    """A reference-cost scenario, not an inferred provider model or invoice.

    Use published platform rates first; otherwise use priced models actually
    seen by this member on that platform before the review. Unknown aliases
    are never assigned another model's identity or billed at benchmark rates.
    """
    from price import (PRICE_CATALOGUE, get_platform_prices, platform_price,
                       resolve_price, normalize_source, usage_day)
    from optimisation import compare
    if os.getenv('SAVINGS_REFERENCE_ESTIMATES', '0') != '1' or row['kind'] not in TOKEN_KINDS:
        return None
    # Reuse/compression only: don't invent either side of a model switch, or
    # calculate a benefit from a context hint with no measured reduction.
    if before.get('model') and after.get('model') and before['model'] != after['model']:
        return None
    if before['input'] <= after['input']:
        return None
    source = normalize_source(platform)
    day = usage_day(row['at'])
    if not day:
        return None
    names = set(PRICE_CATALOGUE.get(source, {})) | set(get_platform_prices().get(source, {}))
    candidates = []

    def consider(model, resolver, basis):
        references = []
        def rates(side):
            record = resolver(model, side['input'])
            if not record:
                return None
            refs = {k: record.get(k) for k in ('kind', 'source', 'snapshot', 'model')}
            refs['reference_model'] = model
            rates = record.get('rates') or {}
            # Require nonnegative, finite numeric input and applicable output rates.
            for name in ('input', 'output') if side.get('output') is not None else ('input',):
                val = rates.get(name)
                if not isinstance(val, (int, float)) or isinstance(val, bool) or not math.isfinite(val) or val < 0:
                    return None
            refs['rates_usd_per_million'] = dict(rates)
            refs['input_tokens_for_tier'] = side['input']
            references.append(refs)
            return rates
        result = compare(before, after, {}, rates)
        value = result['potential_usd_saved']
        if value is not None and math.isfinite(value) and value >= 0:
            candidates.append((value, str(model), result, references, basis))

    # An explicitly chosen reference scenario takes precedence; otherwise
    # select the smallest nonnegative scenario from applicable catalogue entries.
    # Neither path establishes the unknown provider model or its invoice rate.
    import json
    try:
        mapping = json.loads(os.getenv('SAVINGS_REFERENCE_MODELS','{}') or '{}')
        configured = mapping.get(platform_key(platform)) if isinstance(mapping, dict) else None
    except (ValueError, TypeError):
        configured = None
    if isinstance(configured, str) and 0 < len(configured) <= 180:
        consider(configured, lambda m,n: resolve_price(platform,m,row['at'],n,False),
                 'Operator-configured reference model scenario')
    if not candidates:
        for model in sorted(names):
            consider(model, lambda m, n: platform_price(source, m, day, n),
                     'Lowest nonnegative savings scenario among available published platform model rates for the review date')
    if not candidates:
        # Bounded query; no other member's activity and no future model identity.
        from sqlalchemy import func
        rows = c.execute(select(events.c.source, events.c.model).where(
            events.c.org_id == row['org_id'], events.c.user_id == row['user_id'],
            events.c.kind == 'inference', events.c.at <= row['at'], events.c.model.is_not(None),
            events.c.failed.is_(False), events.c.source.in_(tuple(dict.fromkeys((
                platform, source, platform_key(platform), platform_key(platform)+'-otel',
                platform_key(platform)+'-local-log', platform_key(platform)+'-sdk', platform_key(platform)+'-cli'
            ))))
        ).group_by(events.c.source, events.c.model).order_by(func.max(events.c.at).desc()).limit(64)).all()
        for observed_source, model in rows:
            if platform_key(observed_source) == platform_key(platform):
                consider(model, lambda m,n: resolve_price(platform,m,row['at'],n,False),
                         'Lowest nonnegative reference savings among priced models previously observed for this member on this platform')
    if not candidates:
        return None
    _, model, result, references, basis = min(candidates, key=lambda item: (item[0], item[1]))
    basis += f' ({model}). Reference estimate only; the actual model/rate is unavailable. Not provider billing or verified savings.'
    if any(p.get('kind') == 'current_public_reference' for p in references):
        basis += ' Uses current public API reference rates, not historical invoice rates.'
    return revised_comparison(original, platform, result, references, basis, 'reference_benchmark')


def revised_comparison(original, platform, result, references, basis, quality):
    revised = dict(original, platform=platform, potential_usd_saved=result['potential_usd_saved'],
                   potential_cost_percent=result['potential_cost_percent'],
                   potential_input_tokens_saved=result['potential_input_tokens_saved'],
                   model_basis=basis, price_references=references, estimate_quality=quality)
    revised.pop('unpriced_reason', None)
    revised['basis'] = (original.get('original_basis') or original.get('basis') or 'Estimated prompt input at reference rates.') + ' ' + basis
    revised['original_basis'] = original.get('original_basis') or original.get('basis')
    for key in ('before', 'after'):
        revised[key] = dict(original[key], model=result[key]['model'], usd=result[key]['usd'])
    return revised


def recover_comparison(c, row, explicit_model=None):
    """Recover actual reported-model estimates first; optional benchmark second.

    Already priced comparisons are never overwritten, except to upgrade a
    labelled benchmark to a stronger same-session or explicit-model estimate.
    """
    from price import resolve_price
    from optimisation import compare
    original = row.get('comparison') or {}
    benchmarked = original.get('estimate_quality') == 'reference_benchmark'
    if original.get('potential_usd_saved') is not None and not benchmarked:
        return None
    if row['kind'] not in PRICEABLE_KINDS:
        return None
    before, after = original.get('before'), original.get('after')
    if not (valid_side(before) and valid_side(after)):
        return None
    before, after = dict(before), dict(after)
    session = session_candidates(c, row)
    platform = original.get('platform')
    if not platform:
        platforms = {platform_key(source) for source, _, _ in session if platform_key(source)}
        if len(platforms) != 1:
            return None
        platform = platforms.pop()
    # A benchmark must never modify the reported identity. Work on copies so
    # falling back preserves the unknown model/alias rather than substituting it.
    raw_before, raw_after = dict(before), dict(after)
    basis = 'Model reported by client; applicable published reference rates.'
    can_price = True
    if not before.get('model') or not after.get('model'):
        if row['kind'] in MODEL_KINDS:
            can_price = False # candidate and current model must both be known
        else:
            observed = {model for source, model, kind in session if kind == 'inference'
                        and platform_key(source) == platform_key(platform) and model and model.lower() != 'unknown'}
            model = explicit_model or (next(iter(observed)) if len(observed) == 1 else None)
            if not model or any(side.get('model') and side['model'] != model for side in (before, after)):
                can_price = False
            else:
                before['model'] = after['model'] = model
                basis = ('Operator-supplied reference model; estimated, not verified request identity' if explicit_model else
                         'Single observed model in the same session; reference estimate, not request-level confirmation')
    if can_price:
        references = []
        def rates(side):
            price = resolve_price(platform, side['model'], row['at'], side['input'], False)
            if price:
                rates = price.get('rates') or {}
                for key in ('input', 'output') if side.get('output') is not None else ('input',):
                    v = rates.get(key)
                    if isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) or v < 0:
                        return None
                refs = {k: price.get(k) for k in ('kind','source','snapshot','model')}
                refs['rates_usd_per_million'] = dict(rates)
                refs['input_tokens_for_tier'] = side['input']
                references.append(refs)
                return rates
            return None
        result = compare(before, after, {}, rates)
        if result['potential_usd_saved'] is not None:
            if any(p.get('kind') == 'current_public_reference' for p in references):
                basis += ' Current public reference rates, not historical invoice rates.'
            return revised_comparison(original, platform, result, references, basis, 'model_reference')
    if benchmarked:
        return None # retain the previous scenario until better evidence arrives
    return benchmark_comparison(c, row, original, platform, raw_before, raw_after)


def safe_recover_comparison(c, row, explicit_model=None):
    """A missing price must never prevent a popup or an approval being saved.
    Savepoints also recover from SQL errors without poisoning the caller's
    PostgreSQL transaction. Log the error without prompt or credential data."""
    try:
        with c.begin_nested():
            return recover_comparison(c, row, explicit_model)
    except Exception as exc:
        logging.getLogger(__name__).warning('Optimisation pricing deferred (%s)', type(exc).__name__)
        return None


def recoverable(column):
    return or_(column['potential_usd_saved'].as_float().is_(None),
               column['estimate_quality'].as_string() == 'reference_benchmark')


def recover_session_reviews(c, org_id, user_id, sessions, limit=250):
    """Bounded recovery after telemetry is persisted, scoped to owner/session."""
    from store import findings
    if not sessions:
        return 0
    missing = recoverable(findings.c.comparison)
    query = select(findings).where(
        findings.c.org_id == org_id, findings.c.user_id == user_id,
        findings.c.session.in_(sessions), missing,
        findings.c.kind.in_(PRICEABLE_KINDS)
    ).order_by(findings.c.at.desc(), findings.c.id).limit(limit)
    if c.dialect.name == 'postgresql':
        query = query.with_for_update(skip_locked=True)
    rows = c.execute(query).mappings().all()
    count = 0
    for row in rows:
        revised = safe_recover_comparison(c, row)
        if revised is not None:
            count += c.execute(update(findings).where(findings.c.id == row['id'], missing)
                               .values(comparison=revised)).rowcount
    return count


def backfill_reviews(last='', limit=250, model_map=None, accepted_only=False):
    """Recover measured comparisons without overwriting established prices."""
    from store import findings
    missing = recoverable(findings.c.comparison)
    count = 0
    with engine.begin() as c:
        conditions = [findings.c.id > last, missing, findings.c.kind.in_(PRICEABLE_KINDS)]
        if accepted_only:
            conditions.append(findings.c.status.startswith('accepted_', autoescape=True))
        query = select(findings).where(*conditions).order_by(findings.c.id).limit(limit)
        # Serialize competing reconciliation transactions on production PostgreSQL.
        if c.dialect.name == 'postgresql':
            query = query.with_for_update(skip_locked=True)
        rows = c.execute(query).mappings().all()
        for row in rows:
            last = row['id']
            revised = safe_recover_comparison(c, row, (model_map or {}).get(last))
            if revised is not None:
                count += c.execute(update(findings).where(findings.c.id == last, missing)
                                   .values(comparison=revised)).rowcount
    return (last if len(rows) == limit else ''), count


def list_unpriced():
    from store import findings
    import json
    with engine.connect() as c:
        for row in c.execute(select(findings).where(findings.c.status.startswith('accepted_'),
                    findings.c.comparison['potential_usd_saved'].as_float().is_(None))).mappings():
            comparison = row['comparison'] or {}
            print(json.dumps(dict(id=row['id'], kind=row['kind'], platform=comparison.get('platform'),
                 model=(comparison.get('before') or {}).get('model'), at=row['at'],
                 tokens=comparison.get('potential_input_tokens_saved'), session_available=bool(row['session']),
                 reason=('No measurable before/after comparison' if not all(valid_side(comparison.get(k)) for k in ('before','after')) else
                         'Platform, model or applicable reference rate unavailable'))))

def backfill(include_carbon=False, model_map=None, reviews_only=False):
    last='';n=0
    while not reviews_only:
        last,count=backfill_batch(last,include_carbon=include_carbon);n+=count
        if not last:break
    reviews = 0
    while True:
        last, count = backfill_reviews(last, model_map=model_map)
        reviews += count
        if not last:
            break
    print(f'Updated {reviews} reviews and {n} receipts; missing/unknown values without valid data preserved.')
if __name__=='__main__':
    import json, re
    p=argparse.ArgumentParser()
    p.add_argument('--carbon',action='store_true')
    p.add_argument('--reviews-only',action='store_true',help='Recover optimisation estimates without repricing usage receipts')
    p.add_argument('--list-unpriced',action='store_true')
    p.add_argument('--model-map',help='JSON mapping individual review IDs to operator-confirmed reference model IDs')
    args=p.parse_args()
    if args.list_unpriced:
        list_unpriced()
    else:
        models={}
        if args.model_map:
            with open(args.model_map, encoding='utf-8-sig') as file:
                models=json.load(file)
            if not isinstance(models,dict) or not all(isinstance(k,str) and isinstance(v,str) and re.fullmatch(r'[A-Za-z0-9_.:@/+-]{1,180}',v) for k,v in models.items()):
                p.error('Invalid model map')
        backfill(args.carbon, models, args.reviews_only)

"""Convert USD aggregates for presentation; never mutate persisted costs."""
from decimal import Decimal


def convert(amount, source, target, fx):
    if amount is None:
        return None
    value = Decimal(str(amount))
    if source == target:
        return value
    if not fx or not fx.get('rate'):
        return None
    rate = Decimal(str(fx['rate']))
    if not rate.is_finite() or rate <= 0:
        return None
    if (source, target) == ('USD', 'INR'):
        return value * rate
    if (source, target) == ('INR', 'USD'):
        return value / rate
    raise ValueError('Unsupported currency pair')


def number(value):
    return None if value is None else float(value)


def cost_view(row, conf):
    currency = conf['preferred_currency']
    return {**row, 'currency': currency,
            'fx_rate': conf['fx']['rate'] if currency == 'INR' and conf['fx'] else None,
            'fx_date': conf['fx'].get('date') if currency == 'INR' and conf['fx'] else None,
            'estimated_cost': number(convert(row.get('estimated_usd'), 'USD', currency, conf['fx']))}


def finding_view(row, conf):
    comparison = row.get('comparison')
    if not comparison:
        return row
    if row.get('kind') == 'repository_context':
        comparison = {**comparison, 'after': {**comparison['after'], 'input': None, 'usd': None, 'co2_g': None},
                      'potential_input_tokens_saved': None, 'potential_usd_saved': None,
                      'potential_co2_g_saved': None, 'potential_cost_percent': None,
                      'basis': 'Repository hints do not establish avoided provider usage.'}
    currency = conf['preferred_currency']
    def amount(value):
        return number(convert(value, 'USD', currency, conf['fx']))
    return {**row, 'comparison': {**comparison, 'currency': currency,
        'before': {**comparison['before'], 'amount': amount(comparison['before'].get('usd'))},
        'after': {**comparison['after'], 'amount': amount(comparison['after'].get('usd'))},
        'potential_cost_saved': amount(comparison.get('potential_usd_saved')),
        'applied_cost_saved': amount(comparison.get('execution_estimated_usd') if comparison.get('execution_basis') == 'sdk_provider_receipt' else comparison.get('potential_usd_saved') if comparison.get('execution_basis') in ('native_transformed_turn','sdk_reuse') else None)}}


def budget_view(summary, conf, allowed):
    currency = conf['preferred_currency']
    budget_currency = conf['budget_currency']
    fx = conf['fx']
    budget = Decimal(str(conf['monthly_budget'])) if allowed and conf['monthly_budget'] is not None else None
    calls = summary['calls']
    complete = summary['priced_calls'] == calls
    usd = 0 if calls == 0 else (summary.get('estimated_usd') if summary['priced_calls'] > 0 else None)
    spent = convert(usd, 'USD', budget_currency, fx)
    display_budget = convert(budget, budget_currency, currency, fx)
    remaining = budget - spent if budget is not None and spent is not None else None
    percent = 100 * spent / budget if remaining is not None else None
    return {**cost_view({**summary, 'estimated_usd': summary.get('estimated_usd')}, conf),
        'estimated_cost': number(convert(usd, 'USD', currency, fx)),
        'display_budget': number(display_budget),
        'budget_configured': budget is not None,
        'remaining_budget': number(convert(remaining, budget_currency, currency, fx)),
        'budget_percentage': number(percent), 'pricing_complete': complete,
        'forecast_cost': number(convert(summary.get('forecast'), 'USD', currency, fx))}


def usage_balance(summary, conf, allowed, renews_at):
    """Org-wide monitored balance; never a provider-reported quota."""
    calls = summary.get('calls', 0)
    tokens = summary.get('tokens', 0)
    coverage = summary.get('token_coverage', 0)
    token_complete = coverage == calls
    allowance = conf.get('monthly_token_allowance') if allowed else None
    result = dict(mode='usage_only', remaining_percentage=None,
                  partial=False, over_limit=False, renews_at=None,
                  tokens_used=tokens, tokens_remaining=None, token_limit=None)
    if not allowed:
        return result
    if allowance is not None:
        result.update(mode='token_allocation', token_limit=allowance,
                      partial=not token_complete, renews_at=renews_at)
        # A zero total with no fully reported calls is not proof of zero use.
        if calls and coverage == 0 and not tokens:
            return result
        remaining = max(0, allowance - tokens)
        result.update(remaining_percentage=number(Decimal(remaining)*100/Decimal(allowance)),
                      tokens_remaining=remaining, over_limit=tokens>allowance)
        return result
    if summary.get('budget_configured'):
        percent = summary.get('budget_percentage')
        partial = not summary.get('pricing_complete', False)
        result.update(mode='budget', partial=partial, renews_at=renews_at)
        if percent is None:
            return result
        result.update(remaining_percentage=max(0, min(100, 100-percent)), over_limit=percent>100)
        # Estimate only if expenditure and tokens cover the same complete set.
        spent = summary.get('estimated_usd')
        if not partial and token_complete and tokens>0 and spent is not None and spent>0:
            if percent >= 100:
                result['tokens_remaining'] = 0
            elif percent > 0:
                budget = Decimal(str(conf['monthly_budget']))
                spent_in_budget = convert(spent, 'USD', conf['budget_currency'], conf['fx'])
                if spent_in_budget is not None and spent_in_budget > 0:
                    result['tokens_remaining'] = int(max(Decimal(0), (budget-spent_in_budget)*Decimal(tokens)/spent_in_budget))
    return result

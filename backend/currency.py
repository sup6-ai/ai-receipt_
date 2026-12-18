# Module-level docstring explaining that this module converts persisted USD cost aggregates purely for display without mutating stored values.
"""Convert USD aggregates for presentation; never mutate persisted costs."""
# Import Decimal for exact base-10 arithmetic when multiplying or dividing monetary amounts and FX rates.
from decimal import Decimal


# Why we need it: Persisted costs are stored in USD, while UI views and budgets may be configured in INR or USD and require exact decimal conversion.
# What it does: Converts a numeric amount between `USD` and `INR` using the provided FX rate dict, returning `None` when inputs or rates are missing or invalid.
def convert(amount, source, target, fx):
    # Return `None` immediately when no source amount exists so missing costs remain unpriced rather than turning into zero.
    if amount is None:
        # Propagate missing cost data as `None`.
        return None
    # Convert `amount` via `str` into `Decimal` to avoid binary floating-point rounding artifacts.
    value = Decimal(str(amount))
    # Skip FX lookup and return the exact decimal value when source and target currencies already match.
    if source == target:
        # Return the unconverted `Decimal` amount directly.
        return value
    # Abort conversion if no FX configuration dict was supplied or its `rate` entry is missing or falsy.
    if not fx or not fx.get('rate'):
        # Return `None` because cross-currency conversion cannot proceed without a rate.
        return None
    # Parse the configured exchange rate into `Decimal` via `str` for exact precision.
    rate = Decimal(str(fx['rate']))
    # Reject NaN, infinite, zero, or negative exchange rates to prevent invalid math or division by zero.
    if not rate.is_finite() or rate <= 0:
        # Return `None` when the exchange rate is non-finite or non-positive.
        return None
    # Multiply by the USD-to-INR rate when converting from USD into INR.
    if (source, target) == ('USD', 'INR'):
        # Return the INR amount as `value * rate`.
        return value * rate
    # Divide by the USD-to-INR rate when converting an INR figure back into USD.
    if (source, target) == ('INR', 'USD'):
        # Return the USD amount as `value / rate`.
        return value / rate
    # Fail explicitly for any currency pair outside `USD` and `INR` rather than returning a silent wrong number.
    raise ValueError('Unsupported currency pair')


# Why we need it: JSON responses require standard Python floats rather than `Decimal` objects while still preserving `None` for missing values.
# What it does: Converts a `Decimal` or numeric value to `float`, or passes through `None` unchanged.
def number(value):
    # Convert non-null numeric values to `float` for JSON serialization, leaving `None` as `None`.
    return None if value is None else float(value)


# Why we need it: API cost endpoints need each aggregate row enriched with the user's preferred display currency and FX metadata.
# What it does: Returns a shallow copy of `row` augmented with `currency`, optional INR `fx_rate`/`fx_date`, and converted `estimated_cost`.
def cost_view(row, conf):
    # Read the organization's preferred display currency from `conf`.
    currency = conf['preferred_currency']
    # Build a new dict extending `row` with display currency fields without mutating the original row.
    return {**row, 'currency': currency,
            # Include the FX rate only when displaying INR with an FX config present; otherwise emit `None`.
            'fx_rate': conf['fx']['rate'] if currency == 'INR' and conf['fx'] else None,
            # Include the FX rate's effective date when displaying INR with an FX config present; otherwise emit `None`.
            'fx_date': conf['fx'].get('date') if currency == 'INR' and conf['fx'] else None,
            # Convert the persisted `estimated_usd` field into the target display currency as a JSON-safe float.
            'estimated_cost': number(convert(row.get('estimated_usd'), 'USD', currency, conf['fx']))}


# Why we need it: Optimization findings carry before/after/savings USD comparisons that must be rendered in the user's preferred currency.
# What it does: Returns `row` unchanged if no `comparison` block exists, or returns a copy with converted `before`, `after`, and `potential_cost_saved` amounts.
def finding_view(row, conf):
    # Look up the optional `comparison` breakdown attached to the finding row.
    comparison = row.get('comparison')
    # Return the original row as-is when there is no cost comparison section to convert.
    if not comparison:
        # Pass through rows without a `comparison` payload untouched.
        return row
    # Read the preferred display currency once for all fields inside `comparison`.
    currency = conf['preferred_currency']
    # Why we need it: Avoids repeating the USD-to-display-currency conversion and float casting for each comparison subfield.
    # What it does: Converts a USD value into the configured `currency` and returns a `float` or `None`.
    def amount(value):
        # Convert `value` from USD using `conf['fx']` and cast to `float` (or `None`).
        return number(convert(value, 'USD', currency, conf['fx']))
    # Return a new row dict with `comparison` updated to carry `currency` and converted amounts for before, after, and savings.
    return {**row, 'comparison': {**comparison, 'currency': currency,
        # Preserve `before` fields while adding the converted display `amount`.
        'before': {**comparison['before'], 'amount': amount(comparison['before'].get('usd'))},
        # Preserve `after` fields while adding the converted display `amount`.
        'after': {**comparison['after'], 'amount': amount(comparison['after'].get('usd'))},
        # Convert the potential USD savings into the preferred currency.
        'potential_cost_saved': amount(comparison.get('potential_usd_saved'))}}


# Why we need it: Monthly budget dashboards need spend, remaining budget, utilization percentage, and forecast aligned across budget and display currencies.
# What it does: Computes budget progress metrics from `summary` and `conf` (when `allowed`) and returns an enriched cost view dict.
def budget_view(summary, conf, allowed):
    # Read the target display currency for output amounts.
    currency = conf['preferred_currency']
    # Read the currency in which the monthly budget cap itself is denominated.
    budget_currency = conf['budget_currency']
    # Extract the FX config dictionary used for USD/INR conversions.
    fx = conf['fx']
    # Load `monthly_budget` as `Decimal` only when budget features are `allowed` and a budget value is configured.
    budget = Decimal(str(conf['monthly_budget'])) if allowed and conf['monthly_budget'] is not None else None
    # Read total call count in the summary window to distinguish zero-traffic from unpriced-traffic periods.
    calls = summary['calls']
    # Determine whether every call in the window has pricing information available.
    complete = summary['priced_calls'] == calls
    # Treat zero calls as 0 USD spent; otherwise use `estimated_usd` only when at least one call is priced.
    usd = 0 if calls == 0 else (summary.get('estimated_usd') if summary['priced_calls'] > 0 else None)
    # Convert total USD spend into `budget_currency` so spend and budget can be subtracted/divided cleanly.
    spent = convert(usd, 'USD', budget_currency, fx)
    # Convert the configured budget into the preferred display `currency` for presentation.
    display_budget = convert(budget, budget_currency, currency, fx)
    # Calculate remaining budget in `budget_currency` only when both `budget` and `spent` are known.
    remaining = budget - spent if budget is not None and spent is not None else None
    # Compute percentage of budget consumed when `remaining` (and thus both `budget` and `spent`) was successfully computed.
    percent = 100 * spent / budget if remaining is not None else None
    # Merge the base `cost_view` output with budget-specific display fields, percentages, completeness flag, and forecast cost.
    return {**cost_view({**summary, 'estimated_usd': summary.get('estimated_usd')}, conf),
        # Override `estimated_cost` using `usd` (which is 0 when `calls == 0` and `None` if all calls are unpriced).
        'estimated_cost': number(convert(usd, 'USD', currency, fx)),
        # Expose the monthly budget converted to the preferred display currency as a float (or `None`).
        'display_budget': number(display_budget),
        # Indicate whether a monthly budget limit is active and permitted.
        'budget_configured': budget is not None,
        # Convert remaining budget from `budget_currency` into the preferred display currency.
        'remaining_budget': number(convert(remaining, budget_currency, currency, fx)),
        # Expose budget utilization percentage as a float (or `None` if unavailable).
        'budget_percentage': number(percent), 'pricing_complete': complete,
        # Convert the projected monthly forecast from USD into the preferred display currency.
        'forecast_cost': number(convert(summary.get('forecast'), 'USD', currency, fx))}


# Why we need it: Organizations need a unified remaining-allowance view supporting token allocations, cost-budget caps, or plain usage tracking.
# What it does: Derives token/budget balance, percentage remaining, partial-data flags, and estimated remaining tokens from `summary` and `conf`.
def usage_balance(summary, conf, allowed, renews_at):
    """Org-wide monitored balance; never a provider-reported quota."""
    # Read total call count, defaulting to 0 when omitted.
    calls = summary.get('calls', 0)
    # Read total observed tokens across the period, defaulting to 0.
    tokens = summary.get('tokens', 0)
    # Read how many calls reported token usage counts.
    coverage = summary.get('token_coverage', 0)
    # Check whether token reporting covers every recorded call.
    token_complete = coverage == calls
    # Read `monthly_token_allowance` only if quota/allowance features are `allowed`.
    allowance = conf.get('monthly_token_allowance') if allowed else None
    # Initialize the baseline `usage_only` response structure with safe defaults.
    result = dict(mode='usage_only', remaining_percentage=None,
                  partial=False, over_limit=False, renews_at=None,
                  tokens_used=tokens, tokens_remaining=None, token_limit=None)
    # Return the usage-only summary immediately when allowance/budget tracking is not allowed.
    if not allowed:
        # Return baseline token usage without quota metadata.
        return result
    # Prefer explicit token-allocation tracking when a monthly token allowance is configured.
    if allowance is not None:
        # Switch response mode to `token_allocation`, expose `token_limit`, mark whether token coverage is incomplete, and set renewal time.
        result.update(mode='token_allocation', token_limit=allowance,
                      partial=not token_complete, renews_at=renews_at)
        # A zero total with no fully reported calls is not proof of zero use.
        # Guard against reporting 100% remaining when calls occurred without any token telemetry.
        if calls and coverage == 0 and not tokens:
            # Return partial token-allocation metadata without fabricated remaining percentages or counts.
            return result
        # Clamp remaining tokens at zero so overages do not report negative remaining tokens.
        remaining = max(0, allowance - tokens)
        # Populate remaining percentage, remaining token count, and whether usage exceeded the allowance.
        result.update(remaining_percentage=number(Decimal(remaining)*100/Decimal(allowance)),
                      tokens_remaining=remaining, over_limit=tokens>allowance)
        # Return the completed token-allocation balance view.
        return result
    # Fall back to budget-derived balance tracking when no token allowance exists but a monetary budget is active.
    if summary.get('budget_configured'):
        # Read the precomputed percentage of the monetary budget consumed.
        percent = summary.get('budget_percentage')
        # Mark balance as partial when not all calls have complete pricing data.
        partial = not summary.get('pricing_complete', False)
        # Update response to `budget` mode with pricing completeness and renewal timestamp.
        result.update(mode='budget', partial=partial, renews_at=renews_at)
        # Stop early if budget percentage could not be calculated (e.g., missing FX rate or unpriced calls).
        if percent is None:
            # Return budget-mode metadata without percentage or token estimates.
            return result
        # Clamp remaining budget percentage to `[0, 100]` and flag over-budget status when `percent > 100`.
        result.update(remaining_percentage=max(0, min(100, 100-percent)), over_limit=percent>100)
        # Estimate only if expenditure and tokens cover the same complete set.
        # Read total estimated USD spend for ratio-based remaining-token estimation.
        spent = summary.get('estimated_usd')
        # Only project remaining tokens when both pricing and token telemetry are 100% complete and positive spend/tokens exist.
        if not partial and token_complete and tokens>0 and spent is not None and spent>0:
            # Report zero estimated remaining tokens once 100% or more of the budget has been spent.
            if percent >= 100:
                # Set `tokens_remaining` to 0 at or above the budget cap.
                result['tokens_remaining'] = 0
            # Otherwise scale remaining budget by the observed `tokens / spent` ratio when spend is positive.
            elif percent > 0:
                # Convert the configured monthly budget to `Decimal` for exact arithmetic.
                budget = Decimal(str(conf['monthly_budget']))
                # Convert USD spend into `budget_currency` to match `budget` units.
                spent_in_budget = convert(spent, 'USD', conf['budget_currency'], conf['fx'])
                # Proceed with token projection only when converted spend is valid and strictly positive.
                if spent_in_budget is not None and spent_in_budget > 0:
                    # Estimate remaining tokens from `(budget - spent_in_budget) * (tokens / spent_in_budget)`, floored at 0 and cast to `int`.
                    result['tokens_remaining'] = int(max(Decimal(0), (budget-spent_in_budget)*Decimal(tokens)/spent_in_budget))
    # Return the finalized balance dictionary for all modes.
    return result

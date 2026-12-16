# Module for resolving time-bounded, source-scoped model token rates from the local platform catalogue first and recent public API snapshots second.
"""Provider-specific effective rates first; public API reference estimates second."""
# Import json to parse the bundled `model_prices.json` platform rate catalogue at startup.
import json
# Import Path to locate `model_prices.json` relative to this module file.
from pathlib import Path
# Import datetime, timezone, and date to convert Unix timestamps to UTC ISO dates and enforce snapshot freshness windows.
from datetime import datetime, timezone, date
# Import `cost` to compute USD usage cost from a telemetry row and resolved per-token rates.
from telemetry import cost
# Import live reference snapshot accessors and source URL metadata for fallback public API pricing.
from reference_data import get_model_prices, request_model_refresh, MODEL_URL
# Resolve the absolute path to the static platform price catalogue stored alongside `price.py`.
PRICE_FILE=Path(__file__).with_name('model_prices.json')
# Load and parse the static platform-specific rate catalogue once at module import time.
PRICE_CATALOGUE=json.loads(PRICE_FILE.read_text(encoding='utf-8'))
# Group all Copilot telemetry/log source variants that share the `copilot-otel` pricing namespace.
COPILOT={'copilot','copilot-sdk','copilot-cli','copilot-local-log','copilot-otel'}
# Map normalized platform source names to the set of upstream providers permitted for public fallback lookups.
PROVIDERS={'claude':{'anthropic'},'codex':{'openai'},'gemini':{'gemini'},'openai':{'openai'},'anthropic':{'anthropic'}}
# Define the broader set of upstream providers eligible when resolving multi-provider Copilot model IDs.
REFERENCE_PROVIDERS={'openai','anthropic','gemini','mistral','deepseek','xai','cohere'}

# Why we need it: Determines exact, time-valid pricing for a model on a specific telemetry source without cross-platform guessing or backdating.
# What it does: Checks date-bounded and token-tier-bounded rows in `PRICE_CATALOGUE`, falls back to a <=7-day-old public snapshot for exact IDs, or triggers an async refresh.
def resolve_price(source, model, timestamp, input_tokens=None, refresh_missing=True):
    # Return `None` immediately when either the model ID or event timestamp is missing.
    if not model or timestamp is None:
        # Pricing cannot be resolved without a model name and an effective timestamp.
        return None
    # Convert the Unix timestamp to a UTC `YYYY-MM-DD` date string for lexicographical range checks.
    try:
        # Format the UTC calendar date of the usage event.
        day=datetime.fromtimestamp(timestamp,timezone.utc).date().isoformat()
    # Guard against out-of-range, non-numeric, or malformed timestamps.
    except (ValueError,OverflowError,OSError,TypeError):
        # Return `None` instead of crashing pricing on bad timestamp input.
        return None
    # Normalize all Copilot source identifiers to the canonical `copilot-otel` catalogue key.
    source='copilot-otel' if source in COPILOT else source
    # Lowercase the full model identifier for case-insensitive matching.
    full=model.lower()
    # Strip any `@variant` suffix to obtain the base model name used in `PRICE_CATALOGUE`.
    name=full.split('@',1)[0]
    # Scan all platform-specific rate rows configured for this source and base model name.
    for row in PRICE_CATALOGUE.get(source,{}).get(name,[]):
        # Enforce the half-open effective date interval `[valid_from, valid_until)` (or open-ended when `valid_until` is null).
        if not (day>=row['valid_from'] and (row.get('valid_until') is None or day<row['valid_until'])):
            # Skip historical or future rate rows that do not cover `day`.
            continue
        # Skip context-tiered rate rows when the caller did not supply an `input_tokens` count to disambiguate tiers.
        if input_tokens is None and ('max_input_tokens' in row or 'min_input_tokens' in row):
            # Cannot safely pick a tiered rate without knowing input token volume.
            continue
        # When `input_tokens` is provided, verify it falls inside the row's `[min_input_tokens, max_input_tokens]` tier bounds.
        if input_tokens is not None and not (row.get('min_input_tokens',0)<=input_tokens<=row.get('max_input_tokens',float('inf'))):
            # Move to the next tier row if token count falls outside this tier.
            continue
        # Return the first matching platform rate row along with its verification provenance.
        return {'rates':{k:row[k] for k in ('input','output','cached','write') if row.get(k) is not None},'kind':'platform_reference','source':row.get('source_url'),'snapshot':row.get('verified_on'),'model':name}
    # Load the cached public API reference price snapshot if no platform-specific rate matched.
    snapshot=get_model_prices()
    # A current public price has no historical effective date. Never silently backdate it.
    # Allow the public snapshot only for events dated 0 to 7 days after the snapshot date.
    if snapshot and 0 <= (date.fromisoformat(day)-date.fromisoformat(snapshot['date'])).days <= 7:
        # Read the snapshot's model-to-price map.
        candidates=snapshot['models']
        # Strip telemetry transport suffixes to identify the underlying platform name.
        platform=(source or '').removesuffix('-otel').removesuffix('-local-log')
        # Restrict fallback matching to providers valid for this source (all `REFERENCE_PROVIDERS` for Copilot, else the platform's own provider).
        allowed=REFERENCE_PROVIDERS if source=='copilot-otel' else PROVIDERS.get(platform,set())
        # Exact model IDs only; no fuzzy matching or arbitrary version stripping.
        # Collect candidate `(key, row)` pairs from exact unprefixed and `provider/model` keys.
        matches=[]
        # Probe exact `full` and each `provider/full` key in deterministic sorted provider order.
        for key in (full, *(p+'/'+full for p in sorted(allowed))):
            # Look up the exact key in the public snapshot.
            row=candidates.get(key)
            # Accept the match only if its provider belongs to the source's allowed provider set.
            if row and row['provider'] in allowed:
                # Record the matching key and price metadata.
                matches.append((key,row))
        # When the model ID is already provider-qualified (`provider/model`), restrict matching exclusively to that exact key.
        if '/' in full:
            # Look up the explicit provider-qualified key directly.
            row=candidates.get(full)
            # Replace matches with just this exact entry if its provider is permitted.
            if row and row['provider'] in allowed:
                # Overwrite `matches` with the single unambiguous qualified entry.
                matches=[(full,row)]
        # Accept the fallback match only if at least one match exists and all matches agree on `(provider, rates)` unambiguously.
        if matches and len({(r['provider'],tuple(sorted(r['rates'].items()))) for _,r in matches})==1:
            # Unpack the canonical match key and snapshot row.
            key,row=matches[0]
            # Read any maximum input-token threshold attached to the public snapshot entry.
            cap=row.get('max_input_tokens')
            # Ensure the input token count (when known) does not exceed the snapshot entry's supported cap.
            if input_tokens is None or cap is None or input_tokens<=cap:
                # Return the public API reference pricing payload with snapshot provenance.
                return {'rates':row['rates'],'kind':'public_api_reference','source':MODEL_URL,'snapshot':snapshot['date'],'model':key,'provider':row['provider']}
    # Trigger a non-blocking background price refresh if permitted and the source belongs to a known supported platform.
    if refresh_missing and source in ('copilot-otel',*PROVIDERS.keys(),*(p+'-otel' for p in PROVIDERS)):
        # Request an asynchronous refresh of public reference prices for future lookups.
        request_model_refresh()
    # Return `None` when neither the platform catalogue nor a valid recent public snapshot covers this model/timestamp.
    return None

# Why we need it: Provides a convenience wrapper for callers that only need the rate dictionary without pricing provenance metadata.
# What it does: Calls `resolve_price` and returns its `'rates'` dict, or `None` if unresolved.
def get_model_price(source,model,timestamp,input_tokens=None):
    # Resolve the full pricing metadata record for the given source, model, timestamp, and optional token count.
    p=resolve_price(source,model,timestamp,input_tokens)
    # Unwrap and return just the `'rates'` dictionary when resolution succeeded, else `None`.
    return p['rates'] if p else None

# Why we need it: Supplies the effective rate table for platform-catalogued models (e.g. for `model_selection` and `optimisation` comparisons).
# What it does: Resolves active rates at `timestamp` for every model defined in `PRICE_CATALOGUE[source]` without triggering background refreshes.
def current_rates(source,timestamp,input_tokens=None):
    # Normalize Copilot source aliases to the canonical `copilot-otel` catalogue key.
    source='copilot-otel' if source in COPILOT else source
    # Routing candidates are still capability/policy constrained. Do not expose all public models.
    # Build a `{model_name: rates}` dict for every catalogued model on `source` whose rate is currently valid.
    return {name:p['rates'] for name in PRICE_CATALOGUE.get(source,{}) if (p:=resolve_price(source,name,timestamp,input_tokens,False)) is not None}

# Why we need it: Calculates estimated USD cost for a single usage telemetry row and records pricing provenance inside `row['details']`.
# What it does: Resolves the row's price, delegates arithmetic to `telemetry.cost`, annotates `details['pricing']` and `details['price_basis']`, and returns the USD value.
def estimate_usage_cost(row,refresh_missing=True):
    # Resolve pricing metadata using the row's telemetry source, model, timestamp, and input token count.
    p=resolve_price(row.get('source'),row.get('model'),row.get('at'),row.get('input_tokens'),refresh_missing)
    # Return `None` if no valid rate could be determined for this usage row.
    if p is None:
        # Leave cost unset rather than guessing or backdating rates.
        return None
    # Compute the estimated USD cost via `telemetry.cost` keyed by the row's exact model string.
    value=cost(row,{row['model']:p['rates']})
    # When a cost was computed and `row['details']` is a mutable dict, attach pricing audit metadata in-place.
    if value is not None and isinstance(row.get('details'),dict):
        # Store the full resolved pricing provenance object (`rates`, `kind`, `source`, `snapshot`, `model`).
        row['details']['pricing']=p
        # Label whether the estimate came from public API reference rates or the local platform reference catalogue.
        row['details']['price_basis']='Public API reference estimate, not platform billing' if p['kind']=='public_api_reference' else 'Platform reference estimate, not invoice'
    # Return the estimated USD cost (or `None` if `cost()` could not compute a value).
    return value

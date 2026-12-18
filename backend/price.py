"""Central multi-provider pricing resolver.

All token rates are expressed in USD per million tokens.
Platform prices and public API estimates remain separate.
"""

import json
import logging
from pathlib import Path
from datetime import datetime, timezone, date
from reference_data import get_platform_prices
from telemetry import cost
from reference_data import (
    get_model_prices,
    request_model_refresh,
    MODEL_URL
)

log = logging.getLogger(__name__)

PRICE_FILE = Path(__file__).with_name(
    "model_prices.json"
)

PRICE_CATALOGUE = json.loads(
    PRICE_FILE.read_text(encoding="utf-8")
)

COPILOT = {
    "copilot",
    "copilot-sdk",
    "copilot-cli",
    "copilot-local-log",
    "copilot-otel",
}

PROVIDERS = {
    "openai": {"openai"},
    "codex": {"openai"},
    "anthropic": {"anthropic"},
    "claude": {"anthropic"},
    "claude-code": {"anthropic"},
    "gemini": {"gemini"},
    "gemini-cli": {"gemini"},
    "google": {"gemini"},
    "vertex-ai": {"vertex_ai"},
    "vertex_ai": {"vertex_ai"},
    "mistral": {"mistral"},
    "deepseek": {"deepseek"},
    "xai": {"xai"},
    "cohere": {"cohere"},
    "bedrock": {"bedrock"},
    "azure": {"azure"},
    "openrouter": {"openrouter"},
    "groq": {"groq"},
    "fireworks-ai": {"fireworks_ai"},
    "moonshot": {"moonshot", "moonshot_ai"},
}


def normalize_source(source):

    source = str(source or "").strip().lower()

    if source in COPILOT:
        return "copilot-otel"

    return source


def normalize_model(model):

    return str(model or "").strip().lower()


def usage_day(timestamp):

    try:
        if isinstance(timestamp, datetime):

            dt = timestamp

            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)

        else:
            dt = datetime.fromtimestamp(
                float(timestamp),
                timezone.utc
            )

        return dt.astimezone(
            timezone.utc
        ).date().isoformat()

    except (
        ValueError,
        OverflowError,
        OSError,
        TypeError
    ):
        return None


def select_rates(entry, input_tokens):

    limit = entry.get("max_input_tokens")
    if isinstance(limit, (float, int)) and limit > 0 and input_tokens is not None and input_tokens > limit:
        return None
    tiers = entry.get("tiers", [])

    if tiers and input_tokens is None:
        return None

    rates = entry["rates"].copy()

    for tier in sorted(
        tiers,
        key=lambda x: x["above_input_tokens"]
    ):

        if input_tokens > tier["above_input_tokens"]:
            rates = tier["rates"].copy()

    return rates


def platform_price(source, model, day, input_tokens):

    full = normalize_model(model)
    name = full.split("@", 1)[0]

    dynamic = get_platform_prices().get(source, {})
    historical = PRICE_CATALOGUE.get(source, {})

    keys = list(dict.fromkeys((full, name)))

    for key in keys:

        rows = dynamic.get(key, []) + historical.get(key, [])

        for row in rows:

            if day < row["valid_from"]:
                continue

            until = row.get("valid_until")

            if until is not None and day >= until:
                continue

            has_tier = (
                "min_input_tokens" in row
                or "max_input_tokens" in row
            )

            if has_tier and input_tokens is None:
                continue

            if input_tokens is not None:

                minimum = row.get(
                    "min_input_tokens", 0
                )

                maximum = row.get(
                    "max_input_tokens", float("inf")
                )

                if not minimum <= input_tokens <= maximum:
                    continue

            return {
                "rates": {
                    k: row[k]
                    for k in (
                        "input",
                        "output",
                        "cached",
                        "write"
                    )
                    if row.get(k) is not None
                },
                "kind": "platform_reference",
                "source": row.get("source_url"),
                "snapshot": row.get("verified_on"),
                "model": key
            }

    return None


def public_price(source, model, day, input_tokens):

    snapshot = get_model_prices()

    if not snapshot:
        return None

    try:
        snapshot_day = date.fromisoformat(
            snapshot["date"]
        )

        today = datetime.now(
            timezone.utc
        ).date()

        snapshot_age = (today - snapshot_day).days

        event_age = (
            date.fromisoformat(day) - snapshot_day
        ).days

    except (ValueError, TypeError, KeyError):
        return None

    if not 0 <= snapshot_age <= 7:
        return None

    if event_age > 7:
        return None

    candidates = snapshot["models"]

    full = normalize_model(model)
    name = full.split("@", 1)[0]

    platform = (
        source.removesuffix("-otel")
        .removesuffix("-local-log")
    )

    allowed = PROVIDERS.get(platform)

    def provider_allowed(entry):

        return (
            allowed is None
            or entry["provider"] in allowed
        )

    matches = []

    for key in dict.fromkeys((full, name)):

        entry = candidates.get(key)

        if entry and provider_allowed(entry):
            matches.append((key, entry))

        if matches:
            break

    if not matches and "/" not in name:

        for key, entry in candidates.items():

            if not provider_allowed(entry):
                continue

            candidate_model = key.rsplit("/", 1)[-1]

            if candidate_model == name:
                matches.append((key, entry))

    resolved = []

    for key, entry in matches:

        # Do not apply an unsupported scheduled price
        # transition without checking its effective date.
        if entry.get("scheduled_pricing"):
            return None

        rates = select_rates(
            entry, input_tokens
        )

        if rates is None:
            return None

        resolved.append((key, entry, rates))

    signatures = {
        (
            entry["provider"],
            tuple(sorted(rates.items()))
        )
        for _, entry, rates in resolved
    }

    if not resolved or len(signatures) != 1:
        return None

    key, entry, rates = resolved[0]

    return {
        "rates": rates,
        "kind": (
            "current_public_reference"
            if event_age < 0
            else "public_api_reference"
        ),
        "source": MODEL_URL,
        "snapshot": snapshot["date"],
        "model": key,
        "provider": entry["provider"]
    }


def resolve_price(
    source,
    model,
    timestamp,
    input_tokens=None,
    refresh_missing=True
):

    if not model or timestamp is None:
        return None

    day = usage_day(timestamp)

    if day is None:
        return None

    source = normalize_source(source)

    # First use applicable platform-specific rates.
    result = platform_price(
        source,
        model,
        day,
        input_tokens
    )

    if result is not None:
        return result

    # Otherwise use multi-provider API reference rates.
    result = public_price(
        source,
        model,
        day,
        input_tokens
    )

    if result is not None:
        return result

    if refresh_missing:
        request_model_refresh()

    return None


def get_model_price(
    source,
    model,
    timestamp,
    input_tokens=None
):

    result = resolve_price(
        source,
        model,
        timestamp,
        input_tokens
    )

    return result["rates"] if result else None


def current_rates(
    source,
    timestamp,
    input_tokens=None
):

    source = normalize_source(source)

    result = {}

    # Preserve existing model-selection constraints.
    # A priced model is not necessarily available
    # to the user's platform or subscription.
    for model in PRICE_CATALOGUE.get(source, {}):

        price = resolve_price(
            source,
            model,
            timestamp,
            input_tokens,
            False
        )

        if price:
            result[model] = price["rates"]

    return result


def estimate_usage_cost(row, refresh_missing=True):

    details = row.get("details")

    if not isinstance(details, dict):
        details = {}
        row["details"] = details

    if (
        row.get("input_tokens") is None
        or row.get("output_tokens") is None
    ):

        details["pricing_status"] = (
            "incomplete_token_usage"
        )

        return None

    cached = row.get("cached_tokens") or 0
    written = row.get("cache_write") or 0
    if min(cached, written, row["input_tokens"], row["output_tokens"]) < 0 or cached + written > row["input_tokens"]:
        details["pricing_status"] = "inconsistent_token_usage"
        return None

    price = resolve_price(
        row.get("source"),
        row.get("model"),
        row.get("at"),
        row.get("input_tokens"),
        refresh_missing
    )

    if price is None:

        details["pricing_status"] = (
            "pricing_not_resolved"
        )

        log.warning(
            "Unpriced usage: model=%s source=%s "
            "input=%s output=%s",
            row.get("model"),
            row.get("source"),
            row.get("input_tokens"),
            row.get("output_tokens")
        )

        return None

    value = cost(
        row,
        {row["model"]: price["rates"]}
    )

    if value is None:

        details["pricing_status"] = (
            "calculation_failed"
        )

        return None

    details["pricing"] = price
    details["pricing_status"] = "estimated"

    if price["kind"] == "current_public_reference":

        basis = (
            f"Current public API reference from "
            f"{price['snapshot']}; historical rate "
            f"unavailable, not platform billing"
        )

    elif price["kind"] == "public_api_reference":

        basis = (
            "Public API reference estimate, "
            "not platform billing"
        )

    else:

        basis = (
            "Platform reference estimate, "
            "not invoice"
        )

    rates = price["rates"]

    if (
        (
            row.get("cached_tokens") is None
            and rates.get(
                "cached", rates["input"]
            ) != rates["input"]
        )
        or
        (
            row.get("cache_write") is None
            and rates.get(
                "write", rates["input"]
            ) != rates["input"]
        )
    ):

        basis += (
            "; conservative upper estimate for "
            "missing cache usage details"
        )

    details["price_basis"] = basis

    return value
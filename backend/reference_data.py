"""Background fetch of published USD/INR reference rate. No prompt/user data."""
import json, logging, os, threading, urllib.request
from datetime import date, datetime, timezone
from pathlib import Path
log=logging.getLogger(__name__)
URL='https://api.frankfurter.dev/v2/rate/USD/INR'
FX_FILE=Path(os.getenv('REFERENCE_CACHE','/tmp/ai-receipt-fx.json'))
_state=None

def validate(data):
    if data.get('base')!='USD' or data.get('quote')!='INR':raise ValueError('Unexpected currency pair')
    d=date.fromisoformat(data['date']);rate=float(data['rate'])
    age=(datetime.now(timezone.utc).date()-d).days
    if not 0<=age<=7 or not 0<rate<1000:raise ValueError('Invalid or stale rate')
    return {'rate':rate,'date':d.isoformat(),'source':URL,'base':'USD','quote':'INR'}

def get_fx():
    global _state
    try:
        if _state is None:_state=json.loads(FX_FILE.read_text())
        return validate(_state)
    except (OSError,ValueError,TypeError,KeyError):return None

def refresh():
    global _state
    try:
        with urllib.request.urlopen(URL,timeout=8) as response: data=json.loads(response.read(10000))
        _state=validate(data)
        FX_FILE.parent.mkdir(parents=True,exist_ok=True)
        tmp=FX_FILE.with_suffix('.tmp');tmp.write_text(json.dumps(_state));tmp.replace(FX_FILE)
    except Exception as exc:log.warning('Reference FX unavailable (%s); use valid cached quote or USD',type(exc).__name__)

def worker(stop):
    import time
    last_fx=last_prices=None
    cursor = review_cursor = ''
    while not stop.is_set():
        now=time.monotonic()
        if last_fx is None or now-last_fx>=6*3600:
            refresh(); last_fx=now
        if last_prices is None or now-last_prices>=6*3600 or (_refresh_requested.is_set() and now-last_prices>=300):
            _refresh_requested.clear()
            refresh_model_prices()
            refresh_platform_prices()
            last_prices = now
        # Keep the existing refresh worker. Independently retry optimisation
        # history, including blocked requests which produce no later trace.
        # Bounded keyset batches; no additional AI calls or manual backfill.
        try:
            from backfill_prices import backfill_reviews
            review_cursor, count = backfill_reviews(review_cursor, limit=250)
            if count:
                log.info('Recovered estimated savings for %d optimisation reviews', count)
        except Exception as exc:
            log.warning('Optimisation estimate recovery deferred (%s)', type(exc).__name__)
        try:
            from backfill_prices import backfill_batch
            cursor,_=backfill_batch(cursor,limit=250)
        except Exception as exc:
            log.warning('Usage price backfill failed (%s)',type(exc).__name__)
        stop.wait(60)

# Public data only: no LiteLLM SDK, credentials or prompt data sent.
MODEL_URL='https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'
MODEL_FILE=FX_FILE.with_name('model-prices-cache.json')
_model_state=None
_refresh_requested=threading.Event()
_model_lock=threading.Lock()

def validate_models(data):
    import math
    import re

    if not isinstance(data, dict):
        raise ValueError("Invalid model catalogue")

    result = {}

    fields = {
        "input_cost_per_token": "input",
        "output_cost_per_token": "output",
        "cache_read_input_token_cost": "cached",
        "cache_creation_input_token_cost": "write",
    }

    def valid_rate(value):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
            and 0 <= value <= 1
        )

    for name, row in data.items():

        if not isinstance(name, str):
            continue

        if not isinstance(row, dict):
            continue

        if row.get("mode") not in ("chat", "responses"):
            continue

        provider = row.get("litellm_provider")

        if not isinstance(provider, str):
            continue

        base_rates = {}
        context_rates = {}
        variants = {}
        scheduled_standard = []

        # Extract standard pricing.
        for field, target in fields.items():

            value = row.get(field)

            if valid_rate(value):
                base_rates[target] = value * 1_000_000

        if not {"input", "output"} <= base_rates.keys():
            continue

        # Extract context tiers and preserve special rates.
        for field, value in row.items():

            for original, target in fields.items():

                prefix = original + "_"

                if not field.startswith(prefix):
                    continue

                suffix = field[len(prefix):]

                match = re.fullmatch(
                    r"above_(\d+)([km]?)_tokens",
                    suffix
                )

                if match and valid_rate(value):

                    threshold = int(match.group(1))
                    unit = match.group(2)

                    if unit == "k":
                        threshold *= 1000
                    elif unit == "m":
                        threshold *= 1_000_000

                    context_rates.setdefault(
                        threshold, {}
                    )[target] = value * 1_000_000

                elif valid_rate(value):

                    # Preserve special billing rates separately.
                    variants[field] = value * 1_000_000

                break

        # Build standard context tiers.
        tiers = []
        effective = base_rates.copy()

        for threshold in sorted(context_rates):

            effective.update(context_rates[threshold])

            tiers.append({
                "above_input_tokens": threshold,
                "rates": effective.copy()
            })

        # Detect scheduled changes affecting standard pricing.
        scheduled = row.get("scheduled_pricing") or []

        if not isinstance(scheduled, list):
            scheduled = []

        for change in scheduled:

            if not isinstance(change, dict):
                continue

            for field in change:

                if field in fields:
                    scheduled_standard.append(change)
                    break

                if any(
                    re.fullmatch(
                        re.escape(original)
                        + r"_above_\d+[km]?_tokens",
                        field
                    )
                    for original in fields
                ):
                    scheduled_standard.append(change)
                    break

        result[name.strip().lower()] = {
            "provider": provider.strip().lower(),
            "rates": base_rates,
            "tiers": tiers,
            "variants": variants,
            "max_input_tokens": row.get("max_input_tokens"),
            "scheduled_pricing": bool(scheduled_standard),
            "scheduled_changes": scheduled,
            "source": row.get("source") or MODEL_URL
        }

    if not result:
        raise ValueError("No usable catalogue entries")

    return result
def get_model_prices():
    global _model_state
    with _model_lock:
        if _model_state is None:
            try:
                data=json.loads(MODEL_FILE.read_text())
                date.fromisoformat(data['date'])
                _model_state={'date':data['date'],'models':validate_models(data['raw'])}
            except (OSError,ValueError,KeyError,TypeError): return None
        return _model_state

def request_model_refresh():
    _refresh_requested.set()

def refresh_model_prices():
    global _model_state
    try:
        import tempfile
        with urllib.request.urlopen(MODEL_URL,timeout=12) as response:
            raw=response.read(24_000_001)
        if len(raw)>24_000_000: raise ValueError('Catalogue too large')
        data=json.loads(raw); models=validate_models(data)
        stamp=datetime.now(timezone.utc).date().isoformat()
        MODEL_FILE.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',dir=MODEL_FILE.parent,delete=False) as f:
            json.dump({'date':stamp,'raw':data},f); tmp=Path(f.name)
        try: tmp.replace(MODEL_FILE)
        finally: tmp.unlink(missing_ok=True)
        with _model_lock: _model_state={'date':stamp,'models':models}
        return True
    except Exception as exc:
        log.warning('Model catalogue refresh failed (%s); retaining previous snapshot',type(exc).__name__)
        return False
PLATFORM_PRICE_URL = (
    "https://raw.githubusercontent.com/"
    "github/docs/main/data/tables/"
    "copilot/models-and-pricing.yml"
)

PLATFORM_FILE = MODEL_FILE.with_name(
    "platform-prices-cache.json"
)

_platform_state = None
_platform_lock = threading.Lock()


def refresh_platform_prices():

    global _platform_state

    import yaml
    import re
    import math
    import tempfile

    def parse_rate(value):

        if value is None:
            return None

        try:
            rate = float(
                str(value)
                .replace("$", "")
                .replace(",", "")
                .strip()
            )

            if math.isfinite(rate) and rate >= 0:
                return rate

        except (TypeError, ValueError):
            pass

        return None

    try:

        with urllib.request.urlopen(
            PLATFORM_PRICE_URL,
            timeout=15
        ) as response:

            raw = response.read(2_000_001)

        if len(raw) > 2_000_000:
            raise ValueError("Catalogue too large")

        data = yaml.safe_load(raw)

        if not isinstance(data, list):
            raise ValueError("Invalid platform catalogue")

        stamp = datetime.now(
            timezone.utc
        ).date().isoformat()

        models = {}

        for entry in data:

            if not isinstance(entry, dict):
                continue

            label = entry.get("model")

            if not isinstance(label, str):
                continue

            # Remove Markdown footnote markers.
            label = re.sub(
                r"\[\^[^\]]+\]",
                "",
                label
            )

            # Skip special modes until telemetry can
            # identify the applicable billing mode.
            if "(" in label:
                continue

            name = "-".join(
                label.strip().lower().split()
            )

            rates = {
                "input": parse_rate(entry.get("input")),
                "output": parse_rate(entry.get("output")),
                "cached": parse_rate(
                    entry.get("cached_input")
                ),
                "write": parse_rate(
                    entry.get("cache_write")
                )
            }

            if (
                rates["input"] is None
                or rates["output"] is None
            ):
                continue

            row = {
                k: v for k, v in rates.items()
                if v is not None
            }

            row.update({
                "valid_from": stamp,
                "valid_until": None,
                "verified_on": stamp,
                "source_url": PLATFORM_PRICE_URL
            })

            threshold = str(
                entry.get("threshold", "")
            ).strip()

            if threshold.lower() not in (
                "",
                "not applicable",
                "none",
                "n/a"
            ):

                match = re.fullmatch(
                    r"(≤|<=|>)\s*(\d+)\s*([kKmM]?)",
                    threshold
                )

                if not match:
                    continue

                limit = int(match.group(2))
                unit = match.group(3).lower()

                if unit == "k":
                    limit *= 1000
                elif unit == "m":
                    limit *= 1_000_000

                if match.group(1) == ">":
                    row["min_input_tokens"] = limit + 1
                else:
                    row["max_input_tokens"] = limit

            models.setdefault(name, []).append(row)

        if not models:
            raise ValueError("No platform pricing found")

        state = {
            "date": stamp,
            "platforms": {
                "copilot-otel": models
            }
        }

        PLATFORM_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=PLATFORM_FILE.parent,
            delete=False
        ) as file:

            json.dump(state, file)
            temp = Path(file.name)

        try:
            temp.replace(PLATFORM_FILE)
        finally:
            temp.unlink(missing_ok=True)

        with _platform_lock:
            _platform_state = state

        return True

    except Exception as exc:

        log.warning(
            "Platform pricing refresh failed: %s",
            type(exc).__name__
        )

        return False


def get_platform_prices():

    global _platform_state

    with _platform_lock:

        if _platform_state is None:

            try:
                _platform_state = json.loads(
                    PLATFORM_FILE.read_text()
                )

            except (
                OSError,
                ValueError,
                TypeError
            ):
                return {}

        try:

            stamp = date.fromisoformat(
                _platform_state["date"]
            )

            age = (
                datetime.now(timezone.utc).date()
                - stamp
            ).days

            if not 0 <= age <= 7:
                return {}

            return _platform_state["platforms"]

        except (KeyError, ValueError, TypeError):
            return {}
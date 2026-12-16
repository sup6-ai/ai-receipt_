# Module for periodically fetching, validating, and caching public USD/INR FX rates and public LLM model pricing catalogues.
"""Background fetch of published USD/INR reference rate. No prompt/user data."""
# Import standard-library modules: json for cache parsing/serialization, logging for warnings, os for env vars, threading for worker sync/locks, and urllib.request for HTTP fetches.
import json, logging, os, threading, urllib.request
# Import date/datetime/timezone helpers to parse ISO dates and enforce quote freshness in UTC.
from datetime import date, datetime, timezone
# Import Path for filesystem cache paths and atomic file replacements.
from pathlib import Path
# Create a module-scoped logger so background refresh failures are reported cleanly without crashing callers.
log=logging.getLogger(__name__)
# Public Frankfurter API endpoint serving the latest USD-to-INR reference exchange rate.
URL='https://api.frankfurter.dev/v2/rate/USD/INR'
# Disk cache path for the validated FX rate, overridable via REFERENCE_CACHE for persistence across restarts.
FX_FILE=Path(os.getenv('REFERENCE_CACHE','/tmp/ai-receipt-fx.json'))
# In-memory cache holding the most recently validated USD/INR quote dict, or None before first load/fetch.
_state=None

# Why we need it: Untrusted or stale FX payloads from disk or network could distort INR cost conversions if accepted blindly.
# What it does: Verifies the USD/INR currency pair, date freshness (0-7 days), and positive bounded rate, returning a normalized quote dictionary.
def validate(data):
    # Ensure the payload strictly represents a USD-to-INR exchange quote.
    if data.get('base')!='USD' or data.get('quote')!='INR':
        # Reject any mismatched currency pair payload.
        raise ValueError('Unexpected currency pair')
    # Parse the quote's ISO-8601 calendar date.
    d=date.fromisoformat(data['date'])
    # Parse the numeric exchange rate as a float.
    rate=float(data['rate'])
    # Compute how many whole days old the quote date is relative to today in UTC.
    age=(datetime.now(timezone.utc).date()-d).days
    # Reject future-dated or >7-day-old quotes, as well as non-positive or implausibly large (>=1000) USD/INR rates.
    if not 0<=age<=7 or not 0<rate<1000:
        # Raise ValueError so stale or corrupt quotes never enter cache or responses.
        raise ValueError('Invalid or stale rate')
    # Return the canonical validated FX quote dictionary including its source URL.
    return {'rate':rate,'date':d.isoformat(),'source':URL,'base':'USD','quote':'INR'}

# Why we need it: Request handlers need fast access to the current USD/INR rate without blocking on network I/O.
# What it does: Loads the cached FX quote from memory or disk, validates it, and returns the quote dict or None if unavailable/invalid.
def get_fx():
    # Reference the module-level in-memory FX cache so a disk load populates it for subsequent calls.
    global _state
    # Guard against missing/corrupt cache files or invalid/stale cached data.
    try:
        # Lazy-load the cached JSON payload from disk if the in-memory cache is not yet populated.
        if _state is None:
            # Read and deserialize the JSON cache file into `_state`.
            _state=json.loads(FX_FILE.read_text())
        # Re-validate the cached quote (especially date freshness) before returning it.
        return validate(_state)
    # Return None cleanly when the cache file does not exist or fails parsing/validation.
    except (OSError,ValueError,TypeError,KeyError):
        return None

# Why we need it: Keeps the local FX quote fresh in memory and on disk so conversions stay current across restarts.
# What it does: Fetches the latest USD/INR JSON from Frankfurter, validates it, updates `_state`, and atomically writes `FX_FILE`.
def refresh():
    # Reference the module-level in-memory FX cache to update it after validation succeeds.
    global _state
    # Catch any network, HTTP, JSON, validation, or filesystem errors so background workers remain resilient.
    try:
        # Open the public FX endpoint with an 8-second timeout to avoid stalling the background worker.
        with urllib.request.urlopen(URL,timeout=8) as response:
            # Read at most 10 KB from the response and parse it as JSON.
            data=json.loads(response.read(10000))
        # Validate the fetched payload and store the normalized result in memory.
        _state=validate(data)
        # Ensure the parent directory for `FX_FILE` exists before writing.
        FX_FILE.parent.mkdir(parents=True,exist_ok=True)
        # Construct a sibling temporary file path for atomic write-and-replace.
        tmp=FX_FILE.with_suffix('.tmp')
        # Serialize the validated quote JSON to the temporary file.
        tmp.write_text(json.dumps(_state))
        # Atomically replace `FX_FILE` so readers never observe a partially written file.
        tmp.replace(FX_FILE)
    # Log a warning on failure and leave any existing valid cached quote untouched.
    except Exception as exc:
        log.warning('Reference FX unavailable (%s); use valid cached quote or USD',type(exc).__name__)

# Why we need it: Background daemon loop that periodically refreshes public FX rates, model prices, and runs bounded historical price backfills.
# What it does: Polls until `stop` is set, refreshing FX and model catalogues every 6 hours (or on demand after 5 min cooldown) and running a 250-row backfill batch each minute.
def worker(stop):
    # Import time lazily inside the worker to track monotonic intervals across iterations.
    import time
    # Track the monotonic timestamps of the last FX refresh and model price refresh, plus the backfill pagination cursor.
    last_fx=last_prices=None
    # Start the backfill cursor at the beginning on worker startup.
    cursor=''
    # Continue running periodic maintenance ticks until the shutdown Event `stop` is signaled.
    while not stop.is_set():
        # Sample the monotonic clock once per tick to evaluate refresh intervals reliably.
        now=time.monotonic()
        # Refresh the FX rate on startup or once every 6 hours (21,600 seconds).
        if last_fx is None or now-last_fx>=6*3600:
            # Fetch and cache the latest USD/INR quote.
            refresh()
            # Record when the FX refresh ran.
            last_fx=now
        # Refresh the model catalogue on startup, every 6 hours, or when manually requested at least 5 minutes after the previous refresh.
        if last_prices is None or now-last_prices>=6*3600 or (_refresh_requested.is_set() and now-last_prices>=300):
            # Clear the manual refresh flag before starting the fetch.
            _refresh_requested.clear()
            # Fetch, validate, and cache the public model price catalogue.
            refresh_model_prices()
            # Record when the model price refresh ran.
            last_prices=now
        # A small bounded sweep per minute, not a network call per receipt.
        try:
            # Import backfill_batch lazily to avoid circular imports during module initialization.
            from backfill_prices import backfill_batch
            # Backfill pricing metadata for up to 250 historical events and advance the cursor.
            cursor,_=backfill_batch(cursor,limit=250)
        # Log backfill failures without stopping the background worker thread.
        except Exception as exc:
            log.warning('Price backfill failed (%s)',type(exc).__name__)
        # Sleep up to 60 seconds between backfill sweeps, waking immediately if `stop` is set.
        stop.wait(60)

# Public data only: no LiteLLM SDK, credentials or prompt data sent.
MODEL_URL='https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'
# Store the model prices snapshot alongside the FX cache file.
MODEL_FILE=FX_FILE.with_name('model-prices-cache.json')
# Thread-safe in-memory snapshot containing `{'date': ..., 'models': ...}` once loaded or fetched.
_model_state=None
# Cross-thread signal set by callers to trigger an out-of-band model catalogue refresh.
_refresh_requested=threading.Event()
# Mutex protecting reads and writes to `_model_state`.
_model_lock=threading.Lock()

# Why we need it: The raw upstream LiteLLM JSON contains unsupported modes, tiered rates, and unvalidated values that must be sanitized before cost estimation uses them.
# What it does: Filters chat/responses models with flat, finite per-token rates, converts them to USD per 1M tokens, and returns a normalized lowercase model lookup dict.
def validate_models(data):
    # Import math locally to check finiteness of numeric rate fields.
    import math
    # Ensure the top-level decoded JSON payload is a dictionary keyed by model name.
    if not isinstance(data,dict):
        # Reject non-object payloads.
        raise ValueError('Invalid model catalogue')
    # Accumulate sanitized model entries keyed by lowercase model name.
    result={}
    # Inspect each raw model entry in the catalogue.
    for name,row in data.items():
        # Skip invalid keys, overly long model identifiers (>200 chars), or non-dict entries.
        if not isinstance(name,str) or len(name)>200 or not isinstance(row,dict):
            continue
        # Only retain models operating in chat or responses modes.
        if row.get('mode') not in ('chat','responses'):
            continue
        # Extract the provider identifier string required for matching.
        provider=row.get('litellm_provider')
        # Skip entries missing a string provider name.
        if not isinstance(provider,str):
            continue
        # Do not flatten context-tier, regional or other conditional base rates.
        if any('above_' in k and 'token_cost' in k for k in row):
            continue
        # Collect normalized per-million-token prices for supported token categories.
        rates={}
        # Map upstream per-token field names to internal rate keys and validate each value.
        for field,key in [('input_cost_per_token','input'),('output_cost_per_token','output'),('cache_read_input_token_cost','cached'),('cache_creation_input_token_cost','write')]:
            # Look up the candidate per-token cost value.
            value=row.get(field)
            # Accept finite ints/floats (excluding booleans) within [0, 1] USD per token, then scale to USD per 1M tokens.
            if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and 0<=value<=1:
                # Convert cost-per-token to cost-per-million-tokens.
                rates[key]=value*1e6
        # Require both input and output rate keys with at least one non-zero price so free/incomplete stubs are excluded.
        if 'input' not in rates or 'output' not in rates or not (rates['input'] or rates['output']):
            continue
        # Store normalized lowercase provider, rates dict, and validated integer max_input_tokens (or None).
        result[name.lower()]={'provider':provider.lower(),'rates':rates,'max_input_tokens':row.get('max_input_tokens') if isinstance(row.get('max_input_tokens'),int) else None}
    # Fail validation if no usable entries survived filtering so an empty catalogue never overwrites a valid cache.
    if not result:
        # Raise ValueError to preserve any existing snapshot.
        raise ValueError('No usable catalogue entries')
    # Return the validated model price map.
    return result

# Why we need it: Pricing and backfill routines need thread-safe access to the validated model price snapshot without hitting the network.
# What it does: Returns the cached `_model_state`, lazy-loading and validating `MODEL_FILE` on first access, or None if unavailable.
def get_model_prices():
    # Reference the module-level model snapshot cache so lazy disk loading populates it.
    global _model_state
    # Serialize access with `_model_lock` so readers never observe half-updated state.
    with _model_lock:
        # Attempt to load and validate the persisted JSON snapshot if memory cache is empty.
        if _model_state is None:
            # Handle missing, unreadable, malformed, or invalid cache files gracefully.
            try:
                # Read and parse the cached snapshot JSON file from disk.
                data=json.loads(MODEL_FILE.read_text())
                # Verify the snapshot's date stamp is a valid ISO-8601 date.
                date.fromisoformat(data['date'])
                # Validate the raw model entries and populate the in-memory snapshot.
                _model_state={'date':data['date'],'models':validate_models(data['raw'])}
            # Return None when no valid cached snapshot exists yet.
            except (OSError,ValueError,KeyError,TypeError):
                return None
        # Return the validated in-memory model snapshot.
        return _model_state

# Why we need it: Allows callers or API handlers to request an asynchronous model price refresh without blocking on HTTP I/O.
# What it does: Sets `_refresh_requested` so the background worker refreshes model prices on its next eligible tick.
def request_model_refresh():
    # Signal the background worker event flag.
    _refresh_requested.set()

# Why we need it: Updates the local model price catalogue from upstream public data safely with size bounds and atomic disk writes.
# What it does: Downloads up to 24 MB from `MODEL_URL`, validates models, writes `MODEL_FILE` atomically via a temp file, updates `_model_state`, and returns success bool.
def refresh_model_prices():
    # Reference the module-level model snapshot cache to replace it under lock after persistence.
    global _model_state
    # Protect against network errors, oversized responses, invalid JSON/schema, or filesystem failures.
    try:
        # Import tempfile lazily for safe same-directory temporary file creation.
        import tempfile
        # Fetch the public model prices JSON with a 12-second network timeout.
        with urllib.request.urlopen(MODEL_URL,timeout=12) as response:
            # Read up to 24,000,001 bytes so we can detect responses exceeding the 24 MB cap without unbounded memory use.
            raw=response.read(24_000_001)
        # Reject payloads larger than 24 MB to guard memory and disk usage.
        if len(raw)>24_000_000:
            # Abort before parsing an oversized catalogue payload.
            raise ValueError('Catalogue too large')
        # Decode the downloaded JSON payload.
        data=json.loads(raw)
        # Validate and normalize the model entries before touching disk or memory cache.
        models=validate_models(data)
        # Stamp the snapshot with today's UTC ISO date.
        stamp=datetime.now(timezone.utc).date().isoformat()
        # Ensure the cache directory exists before creating the temporary file.
        MODEL_FILE.parent.mkdir(parents=True,exist_ok=True)
        # Create a persistent temp file in the target directory so `replace` is atomic on the same filesystem.
        with tempfile.NamedTemporaryFile(mode='w',dir=MODEL_FILE.parent,delete=False) as f:
            # Write the dated raw catalogue snapshot to the temp file.
            json.dump({'date':stamp,'raw':data},f)
            # Capture the temp file Path for atomic replacement and cleanup.
            tmp=Path(f.name)
        # Atomically move the temp file into `MODEL_FILE` and always remove the temp path if replacement fails.
        try:
            # Replace the destination cache file atomically.
            tmp.replace(MODEL_FILE)
        # Clean up any leftover temporary file if an error occurred before or during replacement.
        finally:
            tmp.unlink(missing_ok=True)
        # Swap the in-memory model snapshot under `_model_lock` for thread-safe visibility.
        with _model_lock:
            _model_state={'date':stamp,'models':models}
        # Report successful catalogue refresh.
        return True
    # Log a warning and retain the previous snapshot on any failure.
    except Exception as exc:
        log.warning('Model catalogue refresh failed (%s); retaining previous snapshot',type(exc).__name__)
        # Report that the refresh did not succeed.
        return False

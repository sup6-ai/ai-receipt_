# Module-level docstring stating that only native inference spans count toward usage totals and no prompt text is retained.
"""Only native inference spans count towards the usage total. No prompt content retained."""
# Import datetime and timezone to convert nanosecond Unix timestamps into timezone-aware UTC datetimes.
from datetime import datetime, timezone
# Import telemetry adapter helpers for extracting allowlisted attributes, token counts, operation names, span IDs, and source platforms.
from telemetry_adapter import first, count, token_counts, operation, copilot, span_id, platform_source

# Why we need it: OTLP resource and span attributes arrive as a list of `{key, value}` objects with typed value wrappers.
# What it does: Flattens an OTLP attribute list into a plain `{key: scalar_value}` dictionary for supported primitive types.
def attrs(items):
    # Initialize the flat key-value map for extracted attributes.
    result={}
    # Iterate over each OTLP attribute entry in `items`.
    for item in items:
        # Extract the typed value wrapper dictionary, defaulting to an empty dict if missing.
        v=item.get('value',{})
        # Extract the attribute key name.
        k=item.get('key')
        # Check the supported OTLP scalar value fields in priority order.
        for typ in ('stringValue','intValue','doubleValue','boolValue'):
            # Store the first matching scalar type under key `k` and stop scanning types for this attribute.
            if typ in v:
                # Assign the extracted scalar value to `result[k]`.
                result[k]=v[typ]
                # Stop checking remaining value types once one matches.
                break
    # Return the flattened attribute dictionary.
    return result

# Why we need it: Span nanosecond timestamps may be strings, ints, or invalid values and must fit within signed 64-bit integer bounds.
# What it does: Safely parses `v` into a non-negative 64-bit integer (`0 <= x <= 2**63 - 1`), returning `None` on invalid or out-of-range inputs.
def integer(v):
    # Guard against non-numeric or overflowing inputs during integer conversion.
    try:
        # Convert `v` to an integer.
        x=int(v)
        # Accept the parsed integer only if it lies within non-negative signed 64-bit bounds.
        return x if 0<=x<=2**63-1 else None
    # Return `None` when conversion fails due to bad type, malformed text, or numeric overflow.
    except (TypeError,ValueError,OverflowError):
        # Signal an unparseable or out-of-range integer.
        return None

# Why we need it: Metadata labels stored in telemetry rows need bounding so oversized attribute strings cannot bloat storage or responses.
# What it does: Converts non-empty values to strings truncated to 180 characters, returning `default` when `x` is `None` or empty.
def short(x,default=None):
    # Stringify and slice to 180 chars when `x` is present and non-empty; otherwise return `default`.
    return str(x)[:180] if x is not None and x!='' else default

# Why we need it: Telemetry events are grouped by organizational ownership labels attached via `receipt.*` attributes.
# What it does: Extracts and bounds org, dept, team, member, and project attributes, defaulting missing values to `'Unassigned'`.
def profile(a):
    # Build the 5-field organizational profile dictionary from `receipt.<field>` attributes.
    return {k:short(a.get('receipt.'+k),'Unassigned') for k in ('org','dept','team','member','project')}

# Why we need it: Ingests raw OpenTelemetry trace payloads and normalizes allowlisted AI inference, tool, and agent spans without retaining prompts.
# What it does: Iterates through `resourceSpans -> scopeSpans -> spans` in `doc` and yields normalized telemetry event dictionaries.
def parse_spans(doc):
    # Walk each resource-level span batch in the OTLP document.
    for rs in doc.get('resourceSpans', []):
        # Flatten the resource attributes dictionary to identify service name and `receipt.*` defaults.
        r = attrs(rs.get('resource', {}).get('attributes', []))
        # Read the OpenTelemetry service name used to identify platform and populate event details.
        service = r.get('service.name', '')
        # Walk each instrumentation scope block under the resource.
        for ss in rs.get('scopeSpans', []):
            # Walk every individual span reported under this instrumentation scope.
            for s in ss.get('spans', []):
                # Flatten the span's own attributes dictionary.
                a = attrs(s.get('attributes', []))
                # Determine the semantic operation name from span attributes or span name prefix.
                op = operation(s, a)
                # Identify the originating coding assistant platform from resource and span metadata.
                platform = platform_source(r, a)
                # Map Gemini CLI OTel operation names onto the canonical operation vocabulary.
                if platform == 'gemini-otel':
                    # Translate `llm_call`, `tool_call`, and `agent_call` to `chat`, `execute_tool`, and `invoke_agent`.
                    op = {'llm_call':'chat','tool_call':'execute_tool','agent_call':'invoke_agent'}.get(op,op)
                # Skip spans that do not represent a supported AI operation or lack a recognized platform source.
                if op not in ('chat', 'execute_tool', 'invoke_agent') or not platform:
                    # Ignore unrecognized or non-AI spans.
                    continue
                # Validate and normalize the 16-byte trace ID to lowercase hex.
                trace = span_id(s.get('traceId'), 16)
                # Validate and normalize the 8-byte span ID to lowercase hex.
                span = span_id(s.get('spanId'), 8)
                # Skip spans missing a valid non-zero trace or span identifier.
                if not trace or not span:
                    # Drop spans that cannot be uniquely identified.
                    continue
                # Parse the span start timestamp in nanoseconds if valid.
                start = integer(s.get('startTimeUnixNano'))
                # Parse the span end timestamp in nanoseconds if valid.
                end = integer(s.get('endTimeUnixNano'))
                # Convert the nanosecond timestamp to a UTC `datetime`, falling back to the current time if invalid.
                try:
                    # Prefer `start` (falling back to `end`), convert nanoseconds to seconds, and build a UTC datetime.
                    at = datetime.fromtimestamp((start or end)/1e9, timezone.utc)
                # Handle missing (`None`), invalid, or out-of-range timestamps gracefully.
                except (TypeError, ValueError, OverflowError, OSError):
                    # Fall back to the ingestion timestamp in UTC when span timing is unusable.
                    at = datetime.now(timezone.utc)
                # Read the OTLP status code to help detect failed operations.
                status = s.get('status', {}).get('code')
                # Map canonical operations to internal telemetry event kinds (`inference`, `telemetry_tool`, `telemetry_agent`).
                kind = {'chat': 'inference', 'execute_tool': 'telemetry_tool', 'invoke_agent': 'telemetry_agent'}[op]
                # Extract input, output, cache-read, and cache-write token counts only for inference (`chat`) spans.
                i, o, read, write = token_counts(a) if op == 'chat' else (None,)*4
                # Assemble non-indexed metadata details including hierarchy, service, usage presence, and local-log timestamp flag.
                details = {'operation': op, 'parent_span': span_id(s.get('parentSpanId'), 8),
                           'span_id': span, 'service': short(service), 'usage_reported': i is not None and o is not None, 'timestamp_approximate': platform == 'cursor-local-log'}
                # Attach model request and time-to-first-token metrics on `chat` spans.
                if op == 'chat':
                    # Record the requested model name bounded to 180 chars.
                    details['requested_model'] = short(a.get('gen_ai.request.model'))
                    # Record Copilot's time-to-first-token latency metric if present and valid.
                    details['ttft_ms'] = count(a, 'copilot_chat.time_to_first_token')
                # Attach the invoked tool name on `execute_tool` spans.
                if op == 'execute_tool':
                    # Record the tool name from `gen_ai.tool.name`, defaulting to `'Unknown'`.
                    details['tool'] = short(a.get('gen_ai.tool.name'), 'Unknown')
                # Yield the normalized telemetry record combining resource and span profile attributes (span overrides resource).
                yield dict(id=f'{trace}:{span}', at=at, source=platform, kind=kind,
                           **profile({**r, **a}), trace=trace,
                           session=short(first(a, 'gen_ai.conversation.id', 'copilot_chat.chat_session_id', 'copilot_chat.session_id')),
                           model=short(first(a, 'gen_ai.response.model', 'gen_ai.request.model', 'model'), 'Unknown') if op == 'chat' else None,
                           input_tokens=i, output_tokens=o, cached_tokens=read, cache_write=write,
                           duration_ms=(end-start)/1e6 if start is not None and end is not None and end>=start else None,
                           failed=bool(a.get('error.type') or status in (2,'2','STATUS_CODE_ERROR')), details=details)

# Why we need it: Estimates monetary cost for a telemetry inference event using configured per-million-token pricing rates.
# What it does: Looks up model pricing (including versionless Copilot keys), validates cache rate prerequisites, and returns the estimated cost or `None`.
def cost(row,rates):
    """Configured token rates are estimates, not invoice/credit totals."""
    # Read the event's model identifier, defaulting to an empty string if absent.
    m=row.get('model') or ''
    # Copilot model keys look like 'id@version'; accept a price entered under the full key, the id, or the version.
    # Look up pricing by exact model key first, falling back to the prefix before `@`.
    p=rates.get(m) or rates.get(m.split('@')[0])
    # Extract input and output token counts from the telemetry row.
    i,o=row.get('input_tokens'),row.get('output_tokens')
    # Return `None` when pricing is missing or either base token count is unknown.
    if not p or i is None or o is None:
        # Cannot estimate cost without both rate card and input/output token counts.
        return None
    # Strip `None` entries from the rate dictionary so `.get(k, default)` treats unset optional rates as missing.
    p={k:v for k,v in p.items() if v is not None}
    # Refuse to guess if cached tokens weren't reported but the model specifies a distinct cached-token rate.
    if row.get('cached_tokens') is None and p.get('cached',p['input'])!=p['input']:
        # Return `None` to avoid mispricing when differentiated cache-read counts are unknown.
        return None
    # Clamp cache-read tokens so they never exceed total input tokens.
    cached=min(i,row.get('cached_tokens') or 0)
    # Clamp cache-write tokens to the remaining non-cached input token budget.
    written=min(i-cached,row.get('cache_write') or 0)
    # Refuse to guess if cache-write tokens weren't reported but the model specifies a distinct cache-write rate.
    if row.get('cache_write') is None and p.get('write',p['input'])!=p['input']:
        # Return `None` to avoid mispricing when differentiated cache-write counts are unknown.
        return None
    # Sum uncached input, cache-read, cache-write, and output token charges (rates are per 1,000,000 tokens).
    return ((i-cached-written)*p['input']+cached*p.get('cached',p['input'])+written*p.get('write',p['input'])+o*p['output'])/1e6


# Why we need it: Provides approximate energy and carbon footprint metrics for telemetry reporting based on configured intensity factors.
# What it does: Multiplies total tokens by `kwh_per_million_tokens` and optionally `kg_co2_per_kwh`, returning `(energy, carbon)` or `(None, None)`.
def environmental_impact(row, settings):
    """Return estimated energy (kWh) and emissions (kg CO2e)."""
    # Read reported input token count from the telemetry row.
    input_tokens = row.get('input_tokens')
    # Read reported output token count from the telemetry row.
    output_tokens = row.get('output_tokens')
    # Read the configured energy intensity factor in kWh per million tokens.
    energy_rate = settings.get('kwh_per_million_tokens')
    # Read the configured grid carbon intensity factor in kg CO2e per kWh.
    carbon_rate = settings.get('kg_co2_per_kwh')
    # Return `(None, None)` if token counts or the energy rate factor are missing.
    if input_tokens is None or output_tokens is None or energy_rate is None:
        # Skip impact calculation when required inputs are unavailable.
        return None, None
    # Compute estimated energy usage in kWh across combined input and output tokens.
    energy = (input_tokens + output_tokens) / 1_000_000 * energy_rate
    # Compute estimated carbon emissions in kg CO2e when `carbon_rate` is configured; otherwise `None`.
    carbon = energy * carbon_rate if carbon_rate is not None else None
    # Return the `(energy, carbon)` estimate tuple.
    return energy, carbon

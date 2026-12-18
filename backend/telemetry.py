"""Only native inference spans count towards the usage total. No prompt content retained."""
from datetime import datetime, timezone
from telemetry_adapter import first, count, token_counts, operation, copilot, span_id, platform_source

def attrs(items):
    result={}
    for item in items:
        v=item.get('value',{}); k=item.get('key')
        for typ in ('stringValue','intValue','doubleValue','boolValue'):
            if typ in v: result[k]=v[typ]; break
    return result

def integer(v):
    try:
        x=int(v); return x if 0<=x<=2**63-1 else None
    except (TypeError,ValueError,OverflowError): return None

def short(x,default=None): return str(x)[:180] if x is not None and x!='' else default

def profile(a):
    return {k:short(a.get('receipt.'+k),'Unassigned') for k in ('org','dept','team','member','project')}

def parse_spans(doc):
    for rs in doc.get('resourceSpans', []):
        r = attrs(rs.get('resource', {}).get('attributes', []))
        service = r.get('service.name', '')
        for ss in rs.get('scopeSpans', []):
            for s in ss.get('spans', []):
                a = attrs(s.get('attributes', []))
                op = operation(s, a)
                platform = platform_source(r, a)
                if platform == 'gemini-otel':
                    op = {'llm_call':'chat','tool_call':'execute_tool','agent_call':'invoke_agent'}.get(op,op)
                if op not in ('chat', 'execute_tool', 'invoke_agent') or not platform:
                    continue
                trace = span_id(s.get('traceId'), 16)
                span = span_id(s.get('spanId'), 8)
                if not trace or not span:
                    continue
                start = integer(s.get('startTimeUnixNano'))
                end = integer(s.get('endTimeUnixNano'))
                try:
                    at = datetime.fromtimestamp((start or end)/1e9, timezone.utc)
                except (TypeError, ValueError, OverflowError, OSError):
                    at = datetime.now(timezone.utc)
                status = s.get('status', {}).get('code')
                kind = {'chat': 'inference', 'execute_tool': 'telemetry_tool', 'invoke_agent': 'telemetry_agent'}[op]
                i, o, read, write = token_counts(a) if op == 'chat' else (None,)*4
                details = {'operation': op, 'parent_span': span_id(s.get('parentSpanId'), 8),
                           'span_id': span, 'service': short(service), 'usage_reported': i is not None and o is not None, 'timestamp_approximate': platform == 'cursor-local-log'}
                if op == 'chat':
                    details['requested_model'] = short(a.get('gen_ai.request.model'))
                    details['ttft_ms'] = count(a, 'copilot_chat.time_to_first_token')
                if op == 'execute_tool':
                    details['tool'] = short(a.get('gen_ai.tool.name'), 'Unknown')
                yield dict(id=f'{trace}:{span}', at=at, source=platform, kind=kind,
                           **profile({**r, **a}), trace=trace,
                           session=short(first(a, 'gen_ai.conversation.id', 'copilot_chat.chat_session_id', 'copilot_chat.session_id')),
                           model=short(first(a, 'gen_ai.response.model', 'gen_ai.request.model', 'model'), 'Unknown') if op == 'chat' else None,
                           input_tokens=i, output_tokens=o, cached_tokens=read, cache_write=write,
                           duration_ms=(end-start)/1e6 if start is not None and end is not None and end>=start else None,
                           failed=bool(a.get('error.type') or status in (2,'2','STATUS_CODE_ERROR')), details=details)

def cost(row,rates):
    """Configured token rates are estimates, not invoice/credit totals."""
    m=row.get('model') or ''
    # Copilot model keys look like 'id@version'; accept a price entered under the full key, the id, or the version.
    p=rates.get(m) or rates.get(m.split('@')[0])
    i,o=row.get('input_tokens'),row.get('output_tokens')
    if not p or i is None or o is None: return None
    p={k:v for k,v in p.items() if v is not None}
    cached_rate=p.get('cached',p['input']); write_rate=p.get('write',p['input'])
    cached_count=row.get('cached_tokens'); write_count=row.get('cache_write')
    cached=min(i,max(0,cached_count or 0))
    written=min(i-cached,max(0,write_count or 0))
    if cached_count is None or write_count is None:
        remaining=i-cached-written
        possible_rates=[p['input']]
        if cached_count is None: possible_rates.append(cached_rate)
        if write_count is None: possible_rates.append(write_rate)
        input_cost=cached*cached_rate+written*write_rate+remaining*max(possible_rates)
    else:
        input_cost=(i-cached-written)*p['input']+cached*cached_rate+written*write_rate
    return (input_cost+o*p['output'])/1e6


def environmental_impact(row, settings):
    """Return estimated energy (kWh) and emissions (kg CO2e)."""
    input_tokens = row.get('input_tokens')
    output_tokens = row.get('output_tokens')
    energy_rate = settings.get('kwh_per_million_tokens')
    carbon_rate = settings.get('kg_co2_per_kwh')
    if input_tokens is None or output_tokens is None or energy_rate is None:
        return None, None
    energy = (input_tokens + output_tokens) / 1_000_000 * energy_rate
    carbon = energy * carbon_rate if carbon_rate is not None else None
    return energy, carbon

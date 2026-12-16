# ==============================================================================
# File: tests/test_telemetry.py
# Purpose: Unit tests for OpenTelemetry (OTLP) span parsing and token cost
#          calculation in backend/telemetry.py.
# Responsibilities:
#   - Construct synthetic OTLP resourceSpans/scopeSpans JSON payloads.
#   - Verify attribute alias resolution, inclusive cache token accounting, and
#     missing/zero token handling.
#   - Verify non-billable tool/agent spans strip sensitive arguments, base64 vs
#     hex trace/span wire ID normalization, and unknown service filtering.
# ==============================================================================

# Standard library imports for path injection, unittest, and base64 wire-ID encoding.
import sys, unittest, base64
# Path resolves the backend/ directory relative to this test file.
from pathlib import Path
# Add backend/ to sys.path so we can import telemetry directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
# Import the OTLP span parser and telemetry cost calculator under test.
from telemetry import parse_spans, cost


# Helper to build an OpenTelemetry attribute object with typed intValue or stringValue.
def attr(k,v):
    # Pick intValue for integer metrics and stringValue for string attributes.
    return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}


# Helper to wrap one or more spans inside a minimal copilot-chat OTLP resourceSpans batch.
def batch(*spans):
    # Return an OTLP JSON envelope tagging the resource with service.name='copilot-chat'.
    return {'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat')]},'scopeSpans':[{'spans':list(spans)}]}]}


# Helper to create an individual OTLP span dict with default trace/span IDs and timestamps.
def span(name, sid='ab'*8, **a):
    # Populate required OTLP timing/ID fields and convert keyword kwargs into OTLP attributes.
    return {'name':name,'traceId':'ab'*16,'spanId':sid,'startTimeUnixNano':'1700000000000000000','endTimeUnixNano':'1700000001000000000','attributes':[attr(k,v) for k,v in a.items()]}


# Unit tests for telemetry.parse_spans and telemetry.cost.
class TelemetryTests(unittest.TestCase):
    # Verify legacy/alias token attributes parse correctly and inclusive cache cost avoids double-charging.
    def test_aliases_and_inclusive_cache(self):
        # Parse a chat span using prompt/completion/cache aliases (1500 prompt includes 1200 cached).
        row, = parse_spans(batch(span('chat model', prompt_tokens=1500, completion_tokens=100, cache_read_tokens=1200, cache_creation_tokens=300, model='m')))
        # Confirm parsed input, output, cached, and cache_write token counts match expected values.
        self.assertEqual((row['input_tokens'],row['output_tokens'],row['cached_tokens'],row['cache_write']), (1500,100,1200,300))
        # Compute cost: 300 uncached*2 + 1200 cached*1 + 300 write*3 + 100 output*4 = 2500 / 1e6 = 0.0025.
        self.assertAlmostEqual(cost(row,{'m':{'input':2,'output':4,'cached':1,'write':3}}),.0025)
    # Verify an explicit 0 in gen_ai.usage.input_tokens wins over non-zero fallback aliases, and missing stays None.
    def test_missing_and_zero(self):
        # Parse a span with gen_ai.usage.input_tokens=0 alongside prompt_tokens=12 and no output tokens.
        row, = parse_spans(batch(span('chat m', **{'gen_ai.usage.input_tokens':0,'prompt_tokens':12})))
        # Zero is a valid count and must NOT fall back to prompt_tokens=12.
        self.assertEqual(row['input_tokens'],0)
        # Absent output tokens must remain None rather than defaulting to 0.
        self.assertIsNone(row['output_tokens'])
    # Verify cache_read_tokens is added when reported input_tokens is smaller than cache_read_tokens.
    def test_cache_adjustment(self):
        # Parse a span where input_tokens (10) excludes cache_read_tokens (100).
        row, = parse_spans(batch(span('chat m',input_tokens=10,cache_read_tokens=100)))
        # Parser normalizes input_tokens to inclusive total (10 + 100 = 110).
        self.assertEqual(row['input_tokens'],110)
    # Verify invoke_agent and execute_tool spans are non-billable and omit raw tool arguments.
    def test_tool_and_agent_not_billable(self):
        # Parse one agent span (even with input_tokens=99) and one tool span carrying sensitive arguments.
        rows=list(parse_spans(batch(span('invoke_agent',input_tokens=99),span('execute_tool read',sid='cd'*8,**{'gen_ai.tool.name':'read','gen_ai.tool.call.arguments':'private'}))))
        # Confirm spans are classified as telemetry_agent and telemetry_tool respectively.
        self.assertEqual([r['kind'] for r in rows],['telemetry_agent','telemetry_tool'])
        # Confirm token counts are cleared to None so agent/tool spans are never billed.
        self.assertTrue(all(r['input_tokens'] is None for r in rows))
        # Confirm sensitive tool argument text ('private') is never retained in parsed output.
        self.assertNotIn('private',str(rows))
    # Verify hex-encoded and base64-encoded traceId/spanId values produce identical normalized event IDs.
    def test_wire_ids(self):
        # Create a hex-ID span `x` and a copy `y` whose traceId and spanId are base64-encoded (protobuf/JSON wire format).
        x=span('chat m'); y=dict(x,traceId=base64.b64encode(bytes.fromhex(x['traceId'])).decode(),spanId=base64.b64encode(bytes.fromhex(x['spanId'])).decode())
        # Confirm both encodings hash/normalize to the exact same row id.
        self.assertEqual(next(parse_spans(batch(x)))['id'],next(parse_spans(batch(y)))['id'])
    # Verify spans from unrecognized service.name resources are ignored completely.
    def test_unknown_service(self):
        # Build a batch and overwrite its resource service.name to 'unrelated'.
        x=batch(span('chat m')); x['resourceSpans'][0]['resource']['attributes']=[attr('service.name','unrelated')]
        # Confirm parse_spans yields zero rows for non-copilot-chat services.
        self.assertEqual(list(parse_spans(x)),[])

# Allow running this test suite directly via `python tests/test_telemetry.py`.
if __name__=='__main__': unittest.main()

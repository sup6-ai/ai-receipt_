import sys, unittest, base64
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from telemetry import parse_spans, cost


def attr(k,v):
    return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}


def batch(*spans):
    return {'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat')]},'scopeSpans':[{'spans':list(spans)}]}]}


def span(name, sid='ab'*8, **a):
    return {'name':name,'traceId':'ab'*16,'spanId':sid,'startTimeUnixNano':'1700000000000000000','endTimeUnixNano':'1700000001000000000','attributes':[attr(k,v) for k,v in a.items()]}


class TelemetryTests(unittest.TestCase):
    def test_generic_provider_source(self):
        doc=batch(span('chat model', **{'gen_ai.provider.name':'openai','gen_ai.request.model':'gpt-4o-mini'}))
        doc['resourceSpans'][0]['resource']['attributes']=[attr('service.name','generic-llm')]
        row,=parse_spans(doc)
        self.assertEqual(row['source'],'openai-otel')
        self.assertEqual(row['model'],'gpt-4o-mini')
    def test_aliases_and_inclusive_cache(self):
        row, = parse_spans(batch(span('chat model', prompt_tokens=1500, completion_tokens=100, cache_read_tokens=1200, cache_creation_tokens=300, model='m')))
        self.assertEqual((row['input_tokens'],row['output_tokens'],row['cached_tokens'],row['cache_write']), (1500,100,1200,300))
        self.assertAlmostEqual(cost(row,{'m':{'input':2,'output':4,'cached':1,'write':3}}),.0025)
    def test_missing_cache_counts_use_conservative_input_rate(self):
        rates={'m':{'input':.15,'cached':.075,'write':.3,'output':.6}}
        self.assertAlmostEqual(cost({'model':'m','input_tokens':1000,'output_tokens':500},rates),.0006)
        row={'model':'m','input_tokens':1000,'output_tokens':500,'cached_tokens':800}
        self.assertAlmostEqual(cost(row,rates),.00042)
    def test_missing_and_zero(self):
        row, = parse_spans(batch(span('chat m', **{'gen_ai.usage.input_tokens':0,'prompt_tokens':12})))
        self.assertEqual(row['input_tokens'],0)
        self.assertIsNone(row['output_tokens'])
    def test_cache_adjustment(self):
        row, = parse_spans(batch(span('chat m',input_tokens=10,cache_read_tokens=100)))
        self.assertEqual(row['input_tokens'],110)
    def test_tool_and_agent_not_billable(self):
        rows=list(parse_spans(batch(span('invoke_agent',input_tokens=99),span('execute_tool read',sid='cd'*8,**{'gen_ai.tool.name':'read','gen_ai.tool.call.arguments':'private'}))))
        self.assertEqual([r['kind'] for r in rows],['telemetry_agent','telemetry_tool'])
        self.assertTrue(all(r['input_tokens'] is None for r in rows))
        self.assertNotIn('private',str(rows))
    def test_wire_ids(self):
        x=span('chat m'); y=dict(x,traceId=base64.b64encode(bytes.fromhex(x['traceId'])).decode(),spanId=base64.b64encode(bytes.fromhex(x['spanId'])).decode())
        self.assertEqual(next(parse_spans(batch(x)))['id'],next(parse_spans(batch(y)))['id'])
    def test_unknown_service(self):
        x=batch(span('chat m')); x['resourceSpans'][0]['resource']['attributes']=[attr('service.name','unrelated')]
        self.assertEqual(list(parse_spans(x)),[])

if __name__=='__main__': unittest.main()

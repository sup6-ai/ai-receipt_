import json, tempfile, unittest, sys
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'integration'),str(root/'backend')]
from local_agents import parse, discover, files, attr
from telemetry import parse_spans
T='2026-12-08T09:00:00+05:30'
class LocalTests(unittest.TestCase):
    def read(self, agent, rows):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'session.jsonl'; p.write_text(''.join(json.dumps({'timestamp':T,**r})+'\n' for r in rows))
            spans=parse(agent,p)
            batch={'resourceSpans':[{'resource':{'attributes':[attr('service.name',agent+'-local-log')]},'scopeSpans':[{'spans':spans}]}]}
            return list(parse_spans(batch))
    def test_claude_snapshots(self):
        m={'id':'m1','model':'claude','usage':{'input_tokens':10,'output_tokens':5,'cache_read_input_tokens':100,'cache_creation_input_tokens':20},'content':[{'type':'tool_use','id':'x','name':'Read','input':{'secret':'private'}}]}
        rows=self.read('claude',[{'type':'assistant','message':m},{'type':'assistant','message':{**m,'usage':{**m['usage'],'output_tokens':9}}}])
        self.assertEqual(len(rows),2); self.assertEqual((rows[0]['input_tokens'],rows[0]['output_tokens']),(130,9)); self.assertNotIn('private',str(rows))
    def test_codex_cumulative(self):
        def row(i,o,c): return {'type':'event_msg','payload':{'type':'token_count','info':{'total_token_usage':{'input_tokens':i,'output_tokens':o,'cached_input_tokens':c}}}}
        rows=self.read('codex',[row(100,20,40),row(100,20,40),row(200,35,100)])
        self.assertEqual([(r['input_tokens'],r['output_tokens']) for r in rows],[(100,20),(100,15)])
    def test_copilot_usage(self):
        rows=self.read('copilot',[{'type':'session.usage_record','id':'u','data':{'usage':{'model':'gpt','inputTokens':100,'outputTokens':10,'cacheReadTokens':50,'cacheWriteTokens':0}}}])
        self.assertEqual(rows[0]['input_tokens'],100); self.assertEqual(rows[0]['source'],'copilot-local-log')
    def test_cursor(self):
        rows=self.read('cursor',[{'role':'assistant','message':{'content':[{'type':'tool_use','id':'t','name':'Read'}]}}]); self.assertEqual(rows[0]['kind'],'telemetry_tool'); self.assertIsNone(rows[0]['input_tokens'])
    def test_discovery(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'.claude/projects/x'; p.mkdir(parents=True); (p/'a.jsonl').touch()
            roots,pattern,_=discover(d)['claude']; self.assertEqual(len(list(files(roots,pattern))),1)
    def test_native_platform(self):
        from telemetry_adapter import platform_source
        self.assertEqual(platform_source({'service.name':'gemini-cli'},{}),'gemini-otel')

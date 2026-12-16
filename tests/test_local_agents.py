# ==============================================================================
# File: tests/test_local_agents.py
# Purpose: Unit tests for parsing local AI coding-agent session logs (Claude,
#          Codex, Copilot, Cursor) into OpenTelemetry-shaped spans and backend
#          telemetry rows, plus log-file discovery and platform attribution.
# Responsibility: Verify token accounting (snapshots, cumulative deltas, cache
#                 tokens), secret stripping of tool arguments, file discovery,
#                 and native OTel platform source mapping.
# ==============================================================================

# Import standard library modules for JSON serialization, temp directories, unit testing, and path setup.
import json, tempfile, unittest, sys
# Import Path to locate project directories and build synthetic session log paths.
from pathlib import Path
# Compute the repository root directory one level above tests/.
root=Path(__file__).resolve().parents[1]
# Prepend integration/ and backend/ to sys.path so local_agents and telemetry modules can be imported directly.
sys.path[:0]=[str(root/'integration'),str(root/'backend')]
# Import log parser, root-directory discovery, file enumeration, and OTel attribute builder from local_agents.
from local_agents import parse, discover, files, attr
# Import the backend OTel span parser that converts OTLP resourceSpans batches into normalized telemetry rows.
from telemetry import parse_spans
# Define a fixed ISO-8601 timestamp string stamped onto every synthetic log entry in these tests.
T='2026-12-08T09:00:00+05:30'
# Test suite covering local agent log parsers, file discovery, and native OTel platform mapping.
class LocalTests(unittest.TestCase):
    # Helper method that writes synthetic JSONL rows to a temp file, parses them as spans, and normalizes via parse_spans.
    def read(self, agent, rows):
        # Create an isolated temporary directory that is deleted automatically after parsing.
        with tempfile.TemporaryDirectory() as d:
            # Write each input row with the shared timestamp as a newline-delimited JSON file.
            p=Path(d)/'session.jsonl'; p.write_text(''.join(json.dumps({'timestamp':T,**r})+'\n' for r in rows))
            # Parse the agent-specific JSONL file into OpenTelemetry span dictionaries.
            spans=parse(agent,p)
            # Wrap the parsed spans into a standard OTLP resourceSpans batch tagged with `<agent>-local-log`.
            batch={'resourceSpans':[{'resource':{'attributes':[attr('service.name',agent+'-local-log')]},'scopeSpans':[{'spans':spans}]}]}
            # Run the backend OTel span parser and materialize the resulting rows as a list.
            return list(parse_spans(batch))
    # Verify Claude assistant snapshot merging sums input+cache tokens, tracks final output tokens, and drops tool secrets.
    def test_claude_snapshots(self):
        # Build a synthetic Claude message containing input/cache tokens and a Read tool_use block with a secret input.
        m={'id':'m1','model':'claude','usage':{'input_tokens':10,'output_tokens':5,'cache_read_input_tokens':100,'cache_creation_input_tokens':20},'content':[{'type':'tool_use','id':'x','name':'Read','input':{'secret':'private'}}]}
        # Parse two streaming snapshots of the same message ID where output_tokens increases from 5 to 9.
        rows=self.read('claude',[{'type':'assistant','message':m},{'type':'assistant','message':{**m,'usage':{**m['usage'],'output_tokens':9}}}])
        # Assert both inference and tool rows exist, total input is 10+100+20=130 with output 9, and 'private' was stripped.
        self.assertEqual(len(rows),2); self.assertEqual((rows[0]['input_tokens'],rows[0]['output_tokens']),(130,9)); self.assertNotIn('private',str(rows))
    # Verify Codex cumulative token_count events compute per-step deltas and ignore duplicate counters.
    def test_codex_cumulative(self):
        # Local factory building a Codex token_count event_msg payload with cumulative input, output, and cached totals.
        def row(i,o,c): return {'type':'event_msg','payload':{'type':'token_count','info':{'total_token_usage':{'input_tokens':i,'output_tokens':o,'cached_input_tokens':c}}}}
        # Feed two identical snapshots (100/20) followed by an incremented snapshot (200/35).
        rows=self.read('codex',[row(100,20,40),row(100,20,40),row(200,35,100)])
        # Assert duplicates emit nothing and the second step emits the delta (100, 15).
        self.assertEqual([(r['input_tokens'],r['output_tokens']) for r in rows],[(100,20),(100,15)])
    # Verify Copilot session.usage_record events map inputTokens and attribute source to copilot-local-log.
    def test_copilot_usage(self):
        # Parse a single Copilot usage_record event containing input, output, and cache token fields.
        rows=self.read('copilot',[{'type':'session.usage_record','id':'u','data':{'usage':{'model':'gpt','inputTokens':100,'outputTokens':10,'cacheReadTokens':50,'cacheWriteTokens':0}}}])
        # Assert input_tokens equals 100 and source reflects the copilot-local-log origin.
        self.assertEqual(rows[0]['input_tokens'],100); self.assertEqual(rows[0]['source'],'copilot-local-log')
    # Verify Cursor assistant tool_use entries emit telemetry_tool rows without fabricating token counts.
    def test_cursor(self):
        # Parse a Cursor assistant row containing a Read tool_use block and check its kind and None input_tokens.
        rows=self.read('cursor',[{'role':'assistant','message':{'content':[{'type':'tool_use','id':'t','name':'Read'}]}}]); self.assertEqual(rows[0]['kind'],'telemetry_tool'); self.assertIsNone(rows[0]['input_tokens'])
    # Verify discover() and files() locate Claude JSONL session transcripts under .claude/projects.
    def test_discovery(self):
        # Create a temporary home directory containing a nested Claude project transcript file.
        with tempfile.TemporaryDirectory() as d:
            # Create the expected `.claude/projects/x` directory structure and touch an empty `a.jsonl` file.
            p=Path(d)/'.claude/projects/x'; p.mkdir(parents=True); (p/'a.jsonl').touch()
            # Retrieve Claude discovery roots/glob pattern and assert exactly 1 matching log file is found.
            roots,pattern,_=discover(d)['claude']; self.assertEqual(len(list(files(roots,pattern))),1)
    # Verify telemetry_adapter maps native Gemini CLI OTel service names to 'gemini-otel'.
    def test_native_platform(self):
        # Import platform_source from the backend telemetry_adapter module.
        from telemetry_adapter import platform_source
        # Assert service.name='gemini-cli' resolves to the normalized platform source 'gemini-otel'.
        self.assertEqual(platform_source({'service.name':'gemini-cli'},{}),'gemini-otel')

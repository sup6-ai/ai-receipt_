# ==============================================================================
# File: tests/test_portable.py
# Purpose: Unit tests for the portable (standalone/local-proxy) integration
#          layer: safe editor config patching & backup/restore, OTel JSON/protobuf
#          privacy scrubbing, worker timestamp cutoffs, and opt-in native advice.
# Responsibility: Verify VS Code/Gemini settings backup/restore preserves user
#                 comments and existing hooks, trace_privacy strips raw prompt
#                 strings from JSON and protobuf traces, and native_advice obeys
#                 per-tool opt-in without leaking routing_text.
# ==============================================================================

# Import standard library modules for unit testing, path setup, JSON, temp directories, and gzip payloads.
import unittest,sys,json,tempfile,gzip
# Import Path to locate project directories and temporary settings files.
from pathlib import Path
# Import patch to mock compression proposals, backend API requests, and user popups in advice tests.
from unittest.mock import patch
# Resolve the repository root and prepend integration/ and backend/ onto sys.path for imports.
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/'integration'),str(root/'backend')]
# Import portable editor/CLI configuration helpers and JSONC-tolerant settings reader.
from portable_platforms import configure_vscode,configure_gemini,configure_advice,restore,read_settings
# Import the OTLP privacy filter that strips prompt text from JSON and protobuf trace payloads.
from trace_privacy import clean
# Import the backend OTel span parser to confirm scrubbed traces still produce valid telemetry rows.
from telemetry import parse_spans
# Import eligible_rows to test the portable worker's high-watermark timestamp cutoff filtering.
from portable_worker import eligible_rows
# Import native_advice.run to test per-platform opt-in prompt advice and blocking/denying responses.
from native_advice import run
# Import attr helper to construct OTLP key-value attribute dictionaries cleanly.
from local_agents import attr

# Test suite covering portable platform patching, trace scrubbing, worker cutoffs, and native advice.
class PortableTests(unittest.TestCase):
    # Verify VS Code settings patching handles JSONC comments/trailing commas and safely restores or aborts if altered.
    def test_configuration_backup_restore(self):
        # Create an isolated temporary directory for the simulated settings.json file.
        with tempfile.TemporaryDirectory() as d:
            # Write a JSONC-style settings.json containing a leading // comment and trailing comma.
            p=Path(d)/'settings.json';original='// comment\n{"editor.fontSize": 15,}\n';p.write_text(original)
            # Patch VS Code OTel config, verify existing keys + captureContent=False, restore, and check exact file match.
            rec=configure_vscode(p,'http://127.0.0.1:1234/cap');self.assertEqual(read_settings(p)['editor.fontSize'],15);self.assertFalse(read_settings(p)['github.copilot.chat.otel.captureContent']);self.assertTrue(restore(rec));self.assertEqual(p.read_text(),original)
            # Re-patch, simulate external user modification ('{}'), and confirm restore() refuses to overwrite ('False').
            rec=configure_vscode(p,'http://127.0.0.1:1234/cap');p.write_text('{}');self.assertFalse(restore(rec));self.assertEqual(p.read_text(),'{}')
    # Verify Gemini settings patching appends hooks without losing user hooks and restores cleanly in reverse order.
    def test_gemini_advice_preserves_existing_hooks(self):
        # Create a temporary directory for a synthetic Gemini CLI settings.json.
        with tempfile.TemporaryDirectory() as d:
            # Seed settings.json with one pre-existing BeforeAgent hook and telemetry.enabled=False.
            p=Path(d)/'settings.json';p.write_text(json.dumps({'hooks':{'BeforeAgent':[{'hooks':[{'command':'old','type':'command'}]}]},'telemetry':{'enabled':False}}))
            # Apply OTel capture config then advice hook config, assert logPrompts=False and 2 hooks exist, then restore both.
            a=configure_gemini(p,'http://127.0.0.1:1234/cap');b=configure_advice(p,'gemini');v=read_settings(p);self.assertFalse(v['telemetry']['logPrompts']);self.assertEqual(len(v['hooks']['BeforeAgent']),2);self.assertTrue(restore(b));self.assertTrue(restore(a));self.assertFalse(read_settings(p)['telemetry']['enabled'])
    # Verify trace_privacy.clean() strips sensitive prompt strings from gzipped JSON OTLP payloads while preserving metrics.
    def test_filter_and_gemini_normalization(self):
        # Construct a Gemini OTLP span embedding 'secret raw prompt' inside span name, input.messages, and event name.
        span={'traceId':'1'*32,'spanId':'2'*16,'name':'secret raw prompt','startTimeUnixNano':'1760000000000000000','attributes':[attr('gen_ai.operation.name','llm_call'),attr('gen_ai.response.model','gemini-test'),attr('gen_ai.usage.input_tokens',12),attr('gen_ai.usage.output_tokens',3),attr('gen_ai.input.messages','secret raw prompt')],'events':[{'name':'secret raw prompt'}]}
        # Wrap the span inside a gemini-cli resourceSpans document that also carries a secret resource attribute.
        doc={'resourceSpans':[{'resource':{'attributes':[attr('service.name','gemini-cli'),attr('secret','secret raw prompt')]},'scopeSpans':[{'spans':[span]}]}]}
        # Compress and scrub the payload, confirm zero secret bytes remain, and verify parse_spans yields 1 gemini-otel inference row.
        result=clean(gzip.compress(json.dumps(doc).encode()),'application/json','gzip');self.assertNotIn(b'secret raw prompt',result);rows=list(parse_spans(json.loads(result)));self.assertEqual(len(rows),1);self.assertEqual((rows[0]['kind'],rows[0]['input_tokens'],rows[0]['output_tokens']),('inference',12,3));self.assertEqual(rows[0]['source'],'gemini-otel')
    # Verify trace_privacy.clean() converts and scrubs binary OTLP protobuf traces without leaking span names.
    def test_proto_filter(self):
        # Import the generated OpenTelemetry ExportTraceServiceRequest protobuf message class.
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        # Populate a minimal copilot-chat protobuf trace with a sensitive span name ('chat private') and 50 input tokens.
        msg=ExportTraceServiceRequest();r=msg.resource_spans.add();a=r.resource.attributes.add();a.key='service.name';a.value.string_value='copilot-chat';s=r.scope_spans.add().spans.add();s.trace_id=b'1'*16;s.span_id=b'2'*8;s.name='chat private';a=s.attributes.add();a.key='gen_ai.usage.input_tokens';a.value.int_value=50
        # Scrub the serialized protobuf payload, assert 'private' was removed, and verify parse_spans reads 1 row.
        result=clean(msg.SerializeToString(),'application/x-protobuf','identity');self.assertNotIn(b'private',result);self.assertEqual(len(list(parse_spans(json.loads(result)))),1)
    # Verify portable_worker.eligible_rows() keeps only spans strictly newer than the cutoff timestamp in seconds.
    def test_reader_cutoff(self):self.assertEqual(eligible_rows('claude',[{'startTimeUnixNano':'1000000000'},{'startTimeUnixNano':'3000000000'}],2),[{'startTimeUnixNano':'3000000000'}])
    # Verify native_advice.run() respects per-agent opt-in, returns block/deny per tool, and omits routing_text.
    def test_advice_opt_in_and_block(self):
        # Build a 40-line repeated error log payload suitable for Caveman repetition compression.
        line='ERROR database connection refused'; p={'prompt':(line+'\n')*40,'session_id':'1'}
        # Define the expected Caveman compressed candidate string.
        candidate=line+'\n… caveman: 39 identical lines elided …\n'
        # Patch proposal generation, backend /api/analyse request, and popup acceptance response.
        with patch('native_advice.caveman_proposal',return_value=(candidate,['caveman'])),patch('native_advice.request',return_value={'findings':[{'kind':'prompt_compression','id':'a'}]}) as req,patch('native_advice.popup',return_value={'status':'accepted_block_requested','kind':'prompt_compression'}):
            # When portable_advice is empty (not opted in), run() must return {} and make no API calls.
            self.assertEqual(run('claude',p,{'portable_advice':[]}),{});req.assert_not_called()
            # When opted in, Claude receives decision='block' while Gemini receives decision='deny'.
            self.assertEqual(run('claude',p,{'portable_advice':['claude']})['decision'],'block');self.assertEqual(run('gemini',p,{'portable_advice':['gemini']})['decision'],'deny')
            # Confirm raw routing_text is stripped/omitted from the metadata payload sent to the backend.
            self.assertNotIn('routing_text',req.call_args_list[0].args[1])

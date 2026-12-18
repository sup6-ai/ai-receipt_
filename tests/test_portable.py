import unittest,sys,json,tempfile,gzip
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).resolve().parents[1];sys.path[:0]=[str(root/'integration'),str(root/'backend')]
from portable_platforms import configure_vscode,configure_gemini,configure_advice,restore,read_settings
from trace_privacy import clean
from telemetry import parse_spans
from portable_worker import eligible_rows
from native_advice import run
from local_agents import attr

class PortableTests(unittest.TestCase):
    def test_configuration_backup_restore(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'settings.json';original='// comment\n{"editor.fontSize": 15,}\n';p.write_text(original)
            rec=configure_vscode(p,'http://127.0.0.1:1234/cap');self.assertEqual(read_settings(p)['editor.fontSize'],15);self.assertFalse(read_settings(p)['github.copilot.chat.otel.captureContent']);self.assertTrue(restore(rec));self.assertEqual(p.read_text(),original)
            rec=configure_vscode(p,'http://127.0.0.1:1234/cap');p.write_text('{}');self.assertFalse(restore(rec));self.assertEqual(p.read_text(),'{}')
    def test_gemini_advice_preserves_existing_hooks(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'settings.json';p.write_text(json.dumps({'hooks':{'BeforeAgent':[{'hooks':[{'command':'old','type':'command'}]}]},'telemetry':{'enabled':False}}))
            a=configure_gemini(p,'http://127.0.0.1:1234/cap');b=configure_advice(p,'gemini');v=read_settings(p);self.assertFalse(v['telemetry']['logPrompts']);self.assertEqual(len(v['hooks']['BeforeAgent']),2);self.assertTrue(restore(b));self.assertTrue(restore(a));self.assertFalse(read_settings(p)['telemetry']['enabled'])
    def test_filter_and_gemini_normalization(self):
        span={'traceId':'1'*32,'spanId':'2'*16,'name':'secret raw prompt','startTimeUnixNano':'1760000000000000000','attributes':[attr('gen_ai.operation.name','llm_call'),attr('gen_ai.response.model','gemini-test'),attr('gen_ai.usage.input_tokens',12),attr('gen_ai.usage.output_tokens',3),attr('gen_ai.input.messages','secret raw prompt')],'events':[{'name':'secret raw prompt'}]}
        doc={'resourceSpans':[{'resource':{'attributes':[attr('service.name','gemini-cli'),attr('secret','secret raw prompt')]},'scopeSpans':[{'spans':[span]}]}]}
        result=clean(gzip.compress(json.dumps(doc).encode()),'application/json','gzip');self.assertNotIn(b'secret raw prompt',result);rows=list(parse_spans(json.loads(result)));self.assertEqual(len(rows),1);self.assertEqual((rows[0]['kind'],rows[0]['input_tokens'],rows[0]['output_tokens']),('inference',12,3));self.assertEqual(rows[0]['source'],'gemini-otel')
    def test_proto_filter(self):
        from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
        msg=ExportTraceServiceRequest();r=msg.resource_spans.add();a=r.resource.attributes.add();a.key='service.name';a.value.string_value='copilot-chat';s=r.scope_spans.add().spans.add();s.trace_id=b'1'*16;s.span_id=b'2'*8;s.name='chat private';a=s.attributes.add();a.key='gen_ai.usage.input_tokens';a.value.int_value=50
        result=clean(msg.SerializeToString(),'application/x-protobuf','identity');self.assertNotIn(b'private',result);self.assertEqual(len(list(parse_spans(json.loads(result)))),1)
    def test_reader_cutoff(self):self.assertEqual(eligible_rows('claude',[{'startTimeUnixNano':'1000000000'},{'startTimeUnixNano':'3000000000'}],2),[{'startTimeUnixNano':'3000000000'}])
    def test_advice_opt_in_and_continue(self):
        line='ERROR database connection refused'; p={'prompt':(line+'\n')*40,'session_id':'1'}
        candidate=line+'\n… caveman: 39 identical lines elided …\n'
        with patch('hook.caveman_proposal',return_value=(candidate,['caveman'])),patch('hook.request',return_value={'findings':[{'kind':'prompt_compression','id':'a','reason':'Shorter input'}]}) as req,patch('hook.popup',return_value={'status':'accepted_block_requested','kind':'prompt_compression'}):
            self.assertEqual(run('claude',p,{'portable_advice':[]}),{});req.assert_not_called()
            self.assertEqual(run('claude',p,{'portable_advice':['claude']}),{})
            self.assertEqual(run('gemini',p,{'portable_advice':['gemini']}),{})
            self.assertNotIn('routing_text',req.call_args_list[0].args[1])

"""Caveman contract tests with controlled CLI results, not a real binary benchmark."""
import json, sys, tempfile, unittest, subprocess
from pathlib import Path
from unittest.mock import patch, Mock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'integration'),str(ROOT/'backend')]
from hybrid_compression import CavemanCompressor, repetitions_preserved
from compression_client import caveman_proposal
from features import features
import hook

LINE='ERROR database connection refused'
LOGS=(LINE+'\n')*40
SHORT=LINE+'\n… caveman: 39 identical lines elided …\n'

def response(candidate,kind='repetition',**extra):
    return Mock(stdout=candidate.encode(),stderr=json.dumps({'content_type':kind,'tokens_before':400,'tokens_after':20,**extra}).encode())

class Tests(unittest.TestCase):
    def setUp(self):
        self.c=CavemanCompressor()
        self.ready=patch.object(self.c,'status',return_value={'caveman_installed':True});self.ready.start();self.addCleanup(self.ready.stop)
    def test_natural_and_code_unchanged(self):
        for prompt, kind in [('brooooo please pls help me understand python programming language','text'), ('Please do not delete 23 records.\nKeep all records.','text'), ('print(1)\n'*40,'code')]:
            with patch('hybrid_compression.subprocess.run', return_value=response(prompt,kind,tokens_after=400)) as run:
                self.assertEqual(self.c.compress(prompt)['proposal'],prompt)
                self.assertEqual(features(prompt,'s')[1],prompt)
                self.assertEqual(run.call_args.args[0][1:],['compress'])
        with patch('hybrid_compression.subprocess.run', return_value=response('omitted details','text')):
            self.assertEqual(self.c.compress('original paragraph '*100)['status'],'no_safe_reduction')
    def test_caveman_repetition(self):
        calls=[response(LOGS,'log',tokens_after=400),response(SHORT),Mock(stdout=b'log\n')]
        with patch('hybrid_compression.subprocess.run',side_effect=calls) as run:
            r=self.c.compress(LOGS);self.assertEqual(r['engines'],['caveman']);self.assertEqual(r['proposal'],SHORT)
            self.assertEqual([c.args[0][1:] for c in run.call_args_list],[['compress'],['compress','--type','repetition'],['detect']])
            self.assertEqual(run.call_args_list[0].kwargs['input'],LOGS.encode())
            self.assertTrue(all(not Path(c.kwargs['cwd']).exists() for c in run.call_args_list))
    def test_wrong_count_dropped_unique_or_unreachable_reference(self):
        for q in [LINE+'\n… caveman: 38 identical lines elided …\n', 'ERROR', 'ccr://abc', SHORT+'other line\n',LINE+'\n… caveman: 999999 identical lines elided …\n']:
            with patch('hybrid_compression.subprocess.run',side_effect=[response(LOGS,'log',tokens_after=400),response(q)]):
                self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        self.assertFalse(repetitions_preserved(LOGS+'ERROR unique detail\n',SHORT))
    def test_mixed_and_fence(self):
        head='Please explain why this is failing.\n'
        cases=[(head+LOGS,head+SHORT,head+LOGS,head+SHORT),(head+'```log\n'+LOGS+'```',head+'```log\n'+SHORT+'```',LOGS,SHORT),(head+'```\n'+LOGS+'```',head+'```\n'+SHORT+'```',LOGS,SHORT)]
        for original, expected, body, compressed in cases:
            with patch('hybrid_compression.subprocess.run',side_effect=[response(body,'log',tokens_after=400),response(compressed),Mock(stdout=b'log\n')]):
                self.assertEqual(self.c.compress(original)['proposal'],expected)
        original=head+'```python\n'+LOGS+'```'
        with patch('hybrid_compression.subprocess.run',return_value=response(LOGS,'log',tokens_after=400)) as run:
            self.assertEqual(self.c.compress(original)['proposal'],original);run.assert_called_once()
    def test_json_preservation(self):
        p=' {\n    "id":  42,\n    "title": "a b",\n    "id": 43\n }\n';q='{"id":42,"title":"a b","id":43}'
        with patch('hybrid_compression.subprocess.run',return_value=response(q,'json')) as run:
            self.assertEqual(self.c.compress(p)['proposal'],q);self.assertEqual(run.call_args.args[0][1:],['compress'])
        for bad in ['{"id":43,"title":"a b"}','{"id":42,"title":"ab","id":43}','{"id":42,"title":"a b","id":44}']:
            with patch('hybrid_compression.subprocess.run',return_value=response(bad,'json')):
                self.assertEqual(self.c.compress(p)['proposal'],p)
    def test_failed_report_and_binary(self):
        for report in [response(SHORT,error='store_failed'),response(SHORT,tokens_after=400),Mock(stdout=SHORT.encode(),stderr=b'invalid json')]:
            with patch('hybrid_compression.subprocess.run',return_value=report):
                self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        with patch('hybrid_compression.subprocess.run',side_effect=[response(LOGS,'log',tokens_after=400),response(SHORT,'text')]):
            self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
        with patch('hybrid_compression.subprocess.run',side_effect=subprocess.TimeoutExpired('engine',5)):
            self.assertEqual(self.c.compress(LOGS)['status'],'timeout')
        with patch.object(self.c,'status',return_value={'caveman_installed':False}):
            self.assertEqual(self.c.compress(LOGS)['status'],'unavailable')
    def test_consent_secrets_and_unavailable(self):
        with patch('compression_client.request') as req:
            self.assertEqual(caveman_proposal(LOGS,{}),(LOGS,[]))
            sensitive='password: supersecret123\n'+LOGS;self.assertEqual(caveman_proposal(sensitive,{'compression_consent':True}),(sensitive,[]));req.assert_not_called()
            p='please explain Python';req.return_value={'proposal':p,'engines':[],'status':'no_safe_reduction'}
            self.assertEqual(caveman_proposal(p,{'compression_consent':True}),(p,[]));req.assert_called_once()
            req.side_effect=TimeoutError();self.assertEqual(caveman_proposal(LOGS,{'compression_consent':True}),(LOGS,[]))
        self.assertEqual(features(LOGS,'s')[1],LOGS)
    def test_native_classification_does_not_authorize_loss(self):
        with patch('hybrid_compression.subprocess.run',side_effect=[response('missing lines','log'),response(SHORT),Mock(stdout=b'text\n')]):
            self.assertEqual(self.c.compress(LOGS)['proposal'],LOGS)
    def test_configurable_limits_and_busy(self):
        with patch.dict('os.environ',{'COMPRESSION_TIMEOUT_SECONDS':'3','COMPRESSION_CONCURRENCY':'1','COMPRESSION_MAX_CHARS':'20'}):
            c=CavemanCompressor();self.assertEqual(c.timeout,3);self.assertEqual(c.concurrency,1)
            self.assertEqual(c.compress(LOGS)['status'],'resource_limit')
            with patch.object(c,'status',return_value={'caveman_installed':True}):
                c.slots.acquire()
                try:self.assertEqual(c.compress('hello')['status'],'busy')
                finally:c.slots.release()
    def test_remote_return(self):
        with patch('compression_client.request',return_value={'proposal':SHORT,'engines':['caveman'],'status':'candidate'}) as req:
            self.assertEqual(caveman_proposal(LOGS,{'compression_consent':True}),(SHORT,['caveman']));self.assertEqual(req.call_args.args[0],'/api/compress')
    def test_popup_and_rewrite(self):
        cfg={'compression_consent':True}
        def request(path,data,config,timeout):
            if path=='/api/analyse':return {'findings':[{'kind':'prompt_compression','id':'f','reason':'test','comparison':{'before':{'input':data['tokens']},'potential_input_tokens_saved':data['tokens']-data['compressed_tokens']}}]}
            return {'updated':1}
        with patch.object(hook,'caveman_proposal',return_value=(SHORT,['caveman'])),patch.object(hook,'request',side_effect=request),patch.object(hook,'popup',return_value={'kind':'prompt_compression','status':'accepted_transform_requested'}) as popup:
            self.assertEqual(hook.main('transform',{'prompt':LOGS,'transformedPrompt':LOGS},cfg),{'modifiedTransformedPrompt':SHORT});popup.assert_called_once()
        with patch.object(hook,'caveman_proposal',return_value=(SHORT,['caveman'])),patch.object(hook,'request',side_effect=request),patch.object(hook,'popup',return_value={'kind':'prompt_compression','status':'rejected'}):
            self.assertEqual(hook.main('transform',{'prompt':LOGS,'transformedPrompt':LOGS},cfg),{})

if __name__=='__main__':unittest.main()

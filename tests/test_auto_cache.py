import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'integration'))
import auto_cache, hook, local_cache, client

class CacheFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = {'url':'http://localhost:8000','token':'paired-test','user':{'id':'member-a','org_id':'org-a'},'legacy':True,'cache_enabled':True,'auto_cache':True,'cache_policy_v2':True}
        self.path = self.root/'Code'/'User'/'workspaceStorage'/'x'/'GitHub.copilot-chat'/'transcripts'/'session-a.jsonl'
        self.path.parent.mkdir(parents=True)
        self.payload = {'cwd':str(self.root/'repo'),'session_id':'session-a','transcript_path':str(self.path),'prompt':'Explain binary search'}
        self.entries = [
            {'type':'session.start','data':{'version':1,'sessionId':'session-a'}},
            {'type':'user.message','data':{'content':'Explain binary search','attachments':[]}},
            {'type':'assistant.turn_start','data':{'turnId':'t'}},
            {'type':'assistant.message','data':{'content':'Binary search halves a sorted search range.','toolRequests':[]}},
            {'type':'assistant.turn_end','data':{'turnId':'t'}}]
        self.write()
        # DPAPI is Windows-only. Exercise real authenticated encryption with a
        # temporary test-vault adapter; live DPAPI is verified on Windows.
        import base64
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        vault=AESGCM(AESGCM.generate_key(bit_length=256))
        def seal(value):
            nonce=os.urandom(12)
            return base64.b64encode(nonce+vault.encrypt(nonce,value.encode(),None)).decode()
        def unseal(value):
            data=base64.b64decode(value)
            return vault.decrypt(data[:12],data[12:],None).decode()
        for p in (patch.object(auto_cache,'HOME',self.root/'device'),patch.object(client,'load',return_value=self.cfg),patch.object(hook,'load',return_value=self.cfg),patch.object(client,'request',return_value=self.cfg['user']),patch.dict(os.environ, {'APPDATA':str(self.root)}), patch.object(local_cache,'HOME',self.root/'cache'),patch.object(local_cache,'cache_supported',return_value=True),patch.object(local_cache,'seal',side_effect=seal),patch.object(local_cache,'unseal',side_effect=unseal)):
            p.start(); self.addCleanup(p.stop)
    def write(self): self.path.write_text('\n'.join(json.dumps(x) for x in self.entries),encoding='utf-8')
    def capture(self,cfg=None,payload=None):
        cfg=cfg or self.cfg;payload=payload or self.payload
        auto_cache.remember_submission(cfg,payload,self.entries[1]['data']['content'])
        return auto_cache.capture(cfg,payload)
    def test_capture_and_hit(self):
        self.assertTrue(self.capture())
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.payload['prompt']),('Binary search halves a sorted search range.',None))
    def test_scope_and_consent(self):
        self.assertTrue(self.capture())
        for cfg,payload in [(self.cfg|{'user':{'id':'member-b'}}, self.payload), (self.cfg|{'auto_cache':False},self.payload),(self.cfg,self.payload|{'cwd':str(self.root/'other')})]:
            self.assertEqual(auto_cache.find(cfg,payload,self.payload['prompt']),(None,None))
    def test_private_attachments_allowed_but_tools_and_shared_attachments_rejected(self):
        # The previously delivered attachment fix is part of the working baseline.
        self.entries[1]['data']['attachments']=['file']; self.write(); self.assertTrue(self.capture())
        self.assertIsNone(auto_cache.read_turn(self.payload, latest=False))
        self.entries[1]['data']['attachments']=[]; self.entries[3]['data']['toolRequests']=[{'toolName':'read'}]; self.write(); self.assertFalse(self.capture())
    def test_multiturn_rejected(self):
        self.entries.append(self.entries[1]); self.write(); self.assertFalse(self.capture())
    def test_sensitive_and_context_prompt_rejected(self):
        self.assertIsNotNone(auto_cache.topic('Explain binary search in my file'))
        self.assertIsNone(auto_cache.topic('password=abcdefg'))
        self.entries[3]['data']['content']='password=abcdefg'; self.write(); self.assertFalse(self.capture())
    def test_latest_completed_text_turn(self):
        prompt='Describe orbital resonance in planetary systems.'
        answer='Orbital resonance occurs when orbital periods have a small integer ratio.'
        self.entries += [{'type':'user.message','data':{'content':prompt}}, {'type':'assistant.turn_start','data':{'turnId':'next'}}, {'type':'assistant.message','data':{'content':answer}}, {'type':'assistant.turn_end','data':{'turnId':'next'}}]
        self.write();auto_cache.remember_submission(self.cfg,self.payload,prompt)
        self.assertTrue(auto_cache.capture(self.cfg,self.payload))
        self.assertEqual(auto_cache.find(self.cfg,self.payload,prompt),(answer,None))
        self.assertIsNone(auto_cache.read_turn(self.payload))  # not standalone for team sharing
    def test_codex_capture_and_cross_platform_review(self):
        cfg = self.cfg | dict(portable_active=True, portable_advice=['codex','copilot','cursor','gemini','claude'])
        path = self.root/'sessions'/'rollout-test-s1.jsonl'
        path.parent.mkdir()
        event = dict(session_id='s1', prompt='hello', cwd=str(self.root))
        rows = [{'type':'session_meta','payload':{'id':'s1'}},
                {'type':'event_msg','payload':{'type':'user_message','message':'hello\n'}},
                {'type':'event_msg','payload':{'type':'agent_message','phase':'final_answer','message':'Welcome!'}}]
        with patch.dict(os.environ, {'CODEX_HOME':str(self.root)}), \
             patch.object(hook.shared_cache, 'private_lookup', return_value=None), \
             patch.object(hook.shared_cache, 'private_publish', return_value=False), \
             patch.object(hook,'request',return_value=cfg['user']), \
             patch.object(hook,'popup',return_value={'kind':'exact_response_cache','status':'accepted_manual'}) as popup:
            hook.main('codex',event,cfg)
            popup.assert_not_called()
            path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
            for platform in cfg['portable_advice']:
                popup.reset_mock()
                result = hook.main(platform,event,cfg)
                popup.assert_called_once()
                self.assertEqual(popup.call_args.args[3], 'Welcome!')
                if platform == 'copilot':
                    self.assertEqual(result,{})
                elif platform == 'cursor':
                    self.assertFalse(result['continue'])
                else:
                    self.assertEqual(result['decision'], 'deny' if platform == 'gemini' else 'block')
            rows.insert(2, {'type':'response_item','payload':{'type':'custom_tool_call'}})
            path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
            self.assertIsNone(auto_cache.read_turn(event | {'transcript_path':str(path)},latest=True))

    def test_multiple_text_messages_in_latest_private_turn(self):
        self.entries.insert(4, {'type':'assistant.message','data':{'content':'Here is another detail.','toolRequests':[]}})
        self.write()
        self.assertTrue(self.capture())
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.payload['prompt'])[0], 'Binary search halves a sorted search range.\n\nHere is another detail.')
        self.assertIsNone(auto_cache.read_turn(self.payload))
    def test_long_history_not_a_matching_restriction(self):
        # Old turns may collectively exceed the per-turn resource budget.
        self.entries += [{'type':'session.info','data':{'detail':'x'*200}} for _ in range(20)]
        self.entries += [{'type':'user.message','data':{'content':'Hi'}},{'type':'assistant.message','data':{'content':'Hello!'}},{'type':'assistant.turn_end','data':{}}]
        self.write()
        with patch.dict(os.environ,{'AI_RECEIPT_TRANSCRIPT_TURN_BYTES':'1000'}):
            self.assertEqual(auto_cache.read_turn(self.payload,latest=True),('Hi','Hello!'))
    def test_private_opt_out(self):
        cfg=self.cfg|{'private_reuse_enabled':False}
        self.assertFalse(auto_cache.remember_submission(cfg,self.payload,self.payload['prompt']))
        self.assertFalse(auto_cache.capture(cfg,self.payload))
    def test_wrong_path_rejected(self):
        self.assertFalse(self.capture(payload=self.payload|{'transcript_path':str(self.root/'other.jsonl')}))
    def test_python_topic(self):
        self.entries[1]['data']['content']='explain python'; self.write(); self.assertTrue(self.capture())
        self.assertIsNotNone(auto_cache.find(self.cfg,self.payload,'explain python')[0])
    def test_arbitrary_subject_and_encryption(self):
        self.entries[1]['data']['content']='Compare types of telescopes and their optical designs'
        self.entries[3]['data']['content']='An optical design can use lenses or mirrors.'
        self.write();self.assertTrue(self.capture())
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.entries[1]['data']['content'])[0],self.entries[3]['data']['content'])
        raw=(self.root/'cache'/'answers-encrypted.sqlite3').read_bytes()
        self.assertNotIn(b'telescopes',raw);self.assertNotIn(b'optical design can use',raw)
        self.assertEqual(auto_cache.find(self.cfg|{'cache_policy_v2':False},self.payload,self.entries[1]['data']['content']),(None,None))
        with patch.object(local_cache,'cache_supported',return_value=False):
            self.assertFalse(local_cache.remember('test','m','answer','scope'))
    def test_hook_end_to_end(self):
        sent=[]
        def req(path,data=None,config=None,timeout=5):
            sent.append((path,data))
            if path=='/api/me': return self.cfg['user']
            if path=='/api/analyse':
                self.assertTrue(data['cache_hit']); return {'findings':[{'id':'r','kind':'exact_repetition'},{'id':'c','kind':'exact_response_cache'}]}
            return {'findings':[]} if path=='/api/tool' else {'updated':1}
        with patch.object(hook,'request',side_effect=req), patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'exact_response_cache'}) as pop:
            auto_cache.remember_submission(self.cfg,self.payload,self.payload['prompt'])
            hook.main('stop',self.payload,self.cfg)
            out=hook.main('prompt',self.payload,self.cfg)
            self.assertIs(out['continue'],False); self.assertEqual(pop.call_args.args[0][0]['kind'],'exact_response_cache'); self.assertIn('Binary search halves',pop.call_args.args[3]); self.assertNotIn('Binary search halves',json.dumps(sent))
        with patch.object(hook,'request',side_effect=req), patch.object(hook,'popup',return_value={'status':'rejected','kind':'exact_response_cache'}):
            self.assertEqual(hook.main('prompt',self.payload,self.cfg),{})
    def test_switch_between_prompt_and_stop_does_not_store(self):
        auto_cache.remember_submission(self.cfg,self.payload,self.payload['prompt'])
        newer=self.cfg|{'token':'other','user':{'id':'member-b','org_id':'org-b'}}
        with patch.object(client,'load',return_value=newer):
            self.assertFalse(auto_cache.capture(newer,self.payload))
    def test_unpaired_stop_does_not_store(self):
        self.assertFalse(auto_cache.capture(self.cfg|{'token':None},self.payload))
    def test_metadata_only_repeat_does_not_block(self):
        with patch.object(hook,'request',return_value={'findings':[{'id':'r','kind':'exact_repetition'}]}), patch.object(hook,'popup',return_value={'status':'accepted_manual','kind':'exact_repetition'}):
            self.assertEqual(hook.main('prompt',self.payload,self.cfg),{})

if __name__=='__main__': unittest.main()

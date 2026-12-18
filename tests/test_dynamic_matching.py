"""Regression checks for arbitrary prompt content; no real provider or DB calls."""
import sys, unittest, uuid
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'integration'))
import hook, auto_cache, shared_cache
from analysis_rules import fingerprint, cache_eligibility

class DynamicMatching(unittest.TestCase):
    def test_arbitrary_topics(self):
        for prompt in ['Explain photosynthesis.', 'Translate hello to Japanese.', 'Describe a supply chain.', 'What is '+uuid.uuid4().hex+'?']:
            with self.subTest(prompt=prompt):
                self.assertTrue(cache_eligibility(prompt)[0]); self.assertIsNotNone(auto_cache.topic(prompt))
                self.assertEqual(fingerprint(prompt),fingerprint(prompt)); self.assertNotEqual(fingerprint(prompt),fingerprint(prompt+' different'))
    def test_native_reuse_decisions(self):
        cfg={'url':'http://localhost:8000','token':'fixture','user':{'id':'a','org_id':'o'},'legacy':True,'cache_enabled':True,'matching_consent':True,'auto_cache':True,'cache_policy_v2':True,'auto_share_answers':True}
        for status in ['accepted_block_requested','rejected']:
            prompt='Explain '+uuid.uuid4().hex
            answer='Actual stored fixture answer '+uuid.uuid4().hex
            event={'prompt':prompt,'sessionId':'fixture','cwd':str(Path.cwd())}
            def popup(items,*args,**kwargs):
                self.assertEqual(items[0]['kind'],'exact_response_cache'); self.assertEqual(args[2],answer)
                self.assertTrue(kwargs['validate_reuse']()); return {'status':status,'kind':'exact_response_cache'}
            with patch.object(auto_cache,'remember_submission'),patch.object(auto_cache,'discard_submission') as discard,patch.object(shared_cache,'native_lookup',return_value=answer),patch.object(shared_cache,'native_confirm',return_value=answer),patch.object(hook,'request',return_value={'findings':[]}),patch.object(hook,'popup',side_effect=popup):
                result=hook.main('prompt',event,cfg)
                if status=='rejected': self.assertEqual(result,{}); discard.assert_not_called()
                else: self.assertIs(result['continue'],False); discard.assert_called_once()
if __name__=='__main__': unittest.main()

import sys, unittest, tempfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import hook, shared_cache, auto_cache

class NativeReuse(unittest.TestCase):
    def setUp(self):
        self.cfg={'url':'http://localhost:8000','token':'test','user':{'id':'a','org_id':'o'},'legacy':True,'cache_enabled':True,'matching_consent':True,'auto_cache':True,'cache_policy_v2':True,'auto_share_answers':True}
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        h=patch.object(auto_cache,'HOME',Path(tmp.name));h.start();self.addCleanup(h.stop)
        self.event={'prompt':'What is Python?','sessionId':'test','cwd':str(Path.cwd())}
    def run_prompt(self, answer, status, legacy=True, confirmed=True):
        cfg=dict(self.cfg,legacy=legacy)
        def popup(items,*args,**kwargs):
            self.assertEqual(items[0]['kind'],'exact_response_cache')
            self.assertEqual(args[2],answer)
            if status in ('accepted_block_requested','accepted_manual') and not kwargs['validate_reuse']():
                return {'status':'rejected','kind':'exact_response_cache'}
            return {'status':status,'kind':'exact_response_cache'}
        with patch.object(hook.shared_cache,'native_lookup',return_value=answer), patch.object(hook.shared_cache,'native_confirm',return_value=answer if confirmed else None), patch.object(hook,'request',return_value={'findings':[{'kind':'exact_repetition'}]}), patch.object(hook,'popup',side_effect=popup) as pop:
            out=hook.main('prompt',self.event,cfg)
            if not answer: pop.assert_not_called()
            return out
    def test_accept_legacy(self): self.assertEqual(self.run_prompt('Actual answer','accepted_block_requested')['decision'],'block')
    def test_reject_unchanged(self): self.assertEqual(self.run_prompt('Actual answer','rejected'),{})
    def test_revoked(self): self.assertEqual(self.run_prompt('Actual answer','accepted_block_requested',confirmed=False),{})
    def test_modern_returns_block_decision(self): self.assertEqual(self.run_prompt('Actual answer','accepted_manual',legacy=False)['decision'],'block')
    def test_fingerprint_only_no_popup(self): self.assertEqual(self.run_prompt(None,'rejected'),{})
    def test_denied_publication(self):
        with patch.object(shared_cache,'request') as req:
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event,review=lambda *a:False));req.assert_not_called()
    def test_approved_publication(self):
        with patch.object(shared_cache,'request',return_value={'id':'approved'}) as req, patch.object(shared_cache,'load',return_value=self.cfg):
            self.assertTrue(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event))
            self.assertEqual(req.call_args.args[0],'/api/hooks/publish'); self.assertEqual(req.call_args.args[1]['answer'],'Actual answer')
    def test_no_dialog_for_account_approved_sharing(self):
        with patch.object(shared_cache,'request',return_value={'id':'approved'}) as req, patch.object(shared_cache,'load',return_value=self.cfg), patch.object(shared_cache,'review_publication',side_effect=AssertionError('unexpected approval popup')):
            self.assertTrue(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event))
            req.assert_called_once()
    def test_disabled_account_approval(self):
        with patch.object(shared_cache,'request') as req:
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg|{'auto_share_answers':False},self.event));req.assert_not_called()
    def test_account_switch(self):
        with patch.object(shared_cache,'load',return_value=self.cfg|{'token':'new-token'}), patch.object(shared_cache,'request') as req:
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event));req.assert_not_called()
    def test_context_attachments_rejected(self): self.assertFalse(shared_cache.native_eligible('What is Python?',self.cfg,dict(self.event,attachments=['private.py'])))
if __name__=='__main__':unittest.main()

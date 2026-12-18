import tempfile, sys, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import hook

class Combined(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        def mock(obj, key, **kwargs):
            p=patch.object(obj,key,**kwargs)
            self.addCleanup(p.stop)
            return p.start()
        p=patch.object(hook.auto_cache,'HOME',Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)
        self.cfg=dict(token='test',url='test',user={'id':'a','org_id':'b'},compression_consent=True)
        self.event=dict(prompt='Please debug the login failure',sessionId='test',cwd=str(Path.cwd()))
        mock(hook.shared_cache,'private_lookup',return_value='saved')
        self.compress=mock(hook,'caveman_proposal',return_value=('Debug login',['caveman']))
        self.popup=mock(hook,'popup',return_value=dict(kind='prompt_compression',status='accepted_transform_requested'))
    def submit(self):
        return hook.main('reuse_prompt',self.event,self.cfg)
    def transform(self):
        return hook.main('transform',dict(self.event,transformedPrompt='context\n'+self.event['prompt']),self.cfg)
    def test_rewrite(self):
        self.assertEqual(self.submit(),{})
        self.assertEqual([i['kind'] for i in self.popup.call_args.args[0]],['exact_response_cache','prompt_compression'])
        self.assertEqual(self.transform(),{'modifiedTransformedPrompt':'context\nDebug login'})
        self.popup.assert_called_once()
    def test_changed(self):
        self.submit()
        self.compress.return_value=('different',['caveman'])
        self.assertEqual(self.transform(),{})
    def test_reuse(self):
        self.popup.return_value=dict(kind='exact_response_cache',status='accepted_block_requested')
        self.assertEqual(self.submit()['decision'],'block')
    def test_original(self):
        self.popup.return_value=dict(kind='prompt_compression',status='rejected')
        self.submit()
        self.assertEqual(self.transform(),{})
        self.popup.assert_called_once()
    def test_no_savings(self):
        self.compress.return_value=(self.event['prompt'],[])
        self.submit()
        self.assertEqual(len(self.popup.call_args.args[0]),1)
    def test_manual(self):
        self.popup.return_value=dict(kind='prompt_compression',status='accepted_block_requested')
        self.assertEqual(hook.main('prompt',self.event,self.cfg),{})
if __name__=='__main__': unittest.main()

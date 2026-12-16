"""Native repository rewrite and loop denial; no paid provider execution."""
import os, subprocess, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import test_account_auto_reuse as base
import hook, function, workspace_context, store
from calibrate_semantic import select_cutoff

class NonExact(unittest.TestCase):
    setUp=base.Flow.setUp
    def test_repository_without_topic_keyword_and_native_rewrite(self):
        root=self.dir/'project';root.mkdir()
        (root/'authentication.py').write_text('def validate_session(token):\n    return bool(token)\n',encoding='utf-8')
        subprocess.run(['git','init','-q',str(root)],check=True)
        subprocess.run(['git','-C',str(root),'add','authentication.py'],check=True)
        prompt='validate_session';cfg=self.cfg|{'repo_index':True,'legacy':False}
        event={'cwd':str(root),'prompt':prompt,'transformedPrompt':prompt,'sessionId':'repo-test'}
        with patch.object(workspace_context,'HOME',self.dir/'repo-index'),patch.object(hook,'caveman_proposal',return_value=(prompt,[])),patch.object(hook,'request',return_value={'findings':[]}):
            with patch.object(hook,'popup',return_value={'status':'accepted_transform_requested','kind':'repository_context'}):
                out=hook.main('transform',event,cfg)
                self.assertIn('authentication.py',out['modifiedTransformedPrompt']);self.assertIn('validate_session',out['modifiedTransformedPrompt'])
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'repository_context'}):
                self.assertEqual(hook.main('transform',event,cfg),{})
    def test_tool_loop_and_native_deny_or_allow(self):
        def request(path,data=None,config=None,timeout=5):
            if path=='/api/tool':return function.tool_event(function.ToolEvent(**data),self.users['a'])
            if path=='/api/decision':return function.decide(function.Decision(**data),self.users['a'])
            return {}
        event={'sessionId':'agent','toolName':'Read','toolArgs':{'path':'test.py'},'toolResult':'unchanged'}
        cfg=self.cfg|{'legacy':False}
        with patch.dict(os.environ,{'TOOL_REPEAT_REVIEW_COUNT':'2','TOOL_LOOP_REPEAT_COUNT':'1','TOOL_LOOP_HISTORY_LIMIT':'5','TOOL_LOOP_WINDOW_SECONDS':'120'}),patch.object(hook,'request',side_effect=request):
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'agent_loop'}) as pop:
                self.assertEqual(hook.main('tool_post',event,cfg),{});pop.assert_not_called()
                self.assertEqual(hook.main('tool_post',event,cfg),{});pop.assert_called_once()
            with patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'redundant_tool'}):
                self.assertEqual(hook.main('tool_pre',event,cfg)['permissionDecision'],'deny')
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'redundant_tool'}):
                self.assertEqual(hook.main('tool_pre',event,cfg),{})
            with patch.object(hook,'popup') as pop:
                self.assertEqual(hook.main('tool_pre',event|{'toolArgs':{'path':'new.py'}},cfg),{});pop.assert_not_called()
    def test_cutoff_selected_from_labelled_evidence_not_constant(self):
        result=select_cutoff([(0.8,True),(0.3,False)],[(0.7,True),(0.2,False)])
        self.assertGreater(result['candidate_threshold'],0.3);self.assertLessEqual(result['candidate_threshold'],0.7)
        failed=select_cutoff([(0.8,True),(0.3,False)],[(0.7,True),(0.5,False)])
        self.assertIsNone(failed['candidate_threshold'])

if __name__=='__main__':unittest.main()

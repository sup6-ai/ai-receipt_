# ==============================================================================
# File: tests/test_nonexact_hook_paths.py
# Purpose: Integration-style unit tests for non-exact hook features: native
#          repository-context prompt rewriting, repeated tool-loop detection and
#          denial, and evidence-based semantic cutoff calibration.
# Responsibility: Verify that git-indexed workspace context enhances prompts on
#                 approval, tool_post/tool_pre hooks enforce loop thresholds and
#                 denial popups, and select_cutoff() rejects uncalibrated data.
# ==============================================================================

"""Native repository rewrite and loop denial; no paid provider execution."""
# Import os, subprocess, tempfile, and unittest for env overrides, git repo init, and test assertions.
import os, subprocess, tempfile, unittest
# Import Path for temporary project directory manipulation.
from pathlib import Path
# Import patch to stub popup UI, HTTP requests, and storage paths during hook runs.
from unittest.mock import patch
# Reuse the Flow.setUp test fixture (in-memory DB, users, config, temp dir) from test_account_auto_reuse.
import test_account_auto_reuse as base
# Import hook entrypoint, backend handlers, workspace context indexer, and store helpers.
import hook, function, workspace_context, store
# Import select_cutoff to verify semantic similarity threshold calibration from labeled evidence.
from calibrate_semantic import select_cutoff

# Test suite covering repository-context rewrites, tool-loop denial, and semantic cutoff selection.
class NonExact(unittest.TestCase):
    # Share Flow.setUp so each test starts with a clean in-memory SQLite DB, user 'a', and temp self.dir.
    setUp=base.Flow.setUp
    # Verify repository indexing matches symbol names without needing a topic keyword and rewrites only if accepted.
    def test_repository_without_topic_keyword_and_native_rewrite(self):
        # Create a temporary project directory inside self.dir to host a miniature git repository.
        root=self.dir/'project';root.mkdir()
        # Write a Python module defining validate_session so the repo indexer has a real symbol to discover.
        (root/'authentication.py').write_text('def validate_session(token):\n    return bool(token)\n',encoding='utf-8')
        # Initialize a quiet git repository in the temporary project folder.
        subprocess.run(['git','init','-q',str(root)],check=True)
        # Stage authentication.py so git ls-files / repository indexing recognizes the file.
        subprocess.run(['git','-C',str(root),'add','authentication.py'],check=True)
        # Build a prompt naming the symbol and enable repo_index in modern (legacy=False) hook config.
        prompt='validate_session';cfg=self.cfg|{'repo_index':True,'legacy':False}
        # Construct the transform hook event pointing cwd at our temporary git project.
        event={'cwd':str(root),'prompt':prompt,'transformedPrompt':prompt,'sessionId':'repo-test'}
        # Redirect repo-index storage to self.dir, disable Caveman proposals, and mock empty /api/analyse findings.
        with patch.object(workspace_context,'HOME',self.dir/'repo-index'),patch.object(hook,'caveman_proposal',return_value=(prompt,[])),patch.object(hook,'request',return_value={'findings':[]}):
            # Simulate the user accepting the repository_context transform popup.
            with patch.object(hook,'popup',return_value={'status':'accepted_transform_requested','kind':'repository_context'}):
                # Run the transform hook and assert the rewritten prompt injects both filename and symbol context.
                out=hook.main('transform',event,cfg)
                # Confirm authentication.py and validate_session appear in modifiedTransformedPrompt.
                self.assertIn('authentication.py',out['modifiedTransformedPrompt']);self.assertIn('validate_session',out['modifiedTransformedPrompt'])
            # Simulate the user rejecting the repository_context popup and verify an empty dict (no rewrite).
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'repository_context'}):
                # Assert rejection leaves transformedPrompt untouched by returning {}.
                self.assertEqual(hook.main('transform',event,cfg),{})
    # Verify repeated tool calls trigger an agent_loop review after threshold and redundant tool_pre can deny execution.
    def test_tool_loop_and_native_deny_or_allow(self):
        # Route hook HTTP calls directly to in-process backend handlers (tool_event and decide) for user 'a'.
        def request(path,data=None,config=None,timeout=5):
            # Forward /api/tool telemetry posts into function.tool_event().
            if path=='/api/tool':return function.tool_event(function.ToolEvent(**data),self.users['a'])
            # Forward /api/decision posts into function.decide().
            if path=='/api/decision':return function.decide(function.Decision(**data),self.users['a'])
            # Return an empty dict for any auxiliary endpoints not exercised by this test.
            return {}
        # Build a synthetic Read tool event on test.py with an unchanged result for loop detection.
        event={'sessionId':'agent','toolName':'Read','toolArgs':{'path':'test.py'},'toolResult':'unchanged'}
        # Configure modern hook mode (legacy=False) so tool_pre returns permissionDecision='deny'.
        cfg=self.cfg|{'legacy':False}
        # Set low deterministic loop thresholds via env vars and wire hook.request to our in-process router.
        with patch.dict(os.environ,{'TOOL_REPEAT_REVIEW_COUNT':'2','TOOL_LOOP_REPEAT_COUNT':'1','TOOL_LOOP_HISTORY_LIMIT':'5','TOOL_LOOP_WINDOW_SECONDS':'120'}),patch.object(hook,'request',side_effect=request):
            # Test tool_post loop alerting: first call stays silent, second call triggers the agent_loop popup.
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'agent_loop'}) as pop:
                # First Read('test.py') post records history without popping up yet.
                self.assertEqual(hook.main('tool_post',event,cfg),{});pop.assert_not_called()
                # Second identical Read('test.py') hits TOOL_REPEAT_REVIEW_COUNT=2 and invokes popup once.
                self.assertEqual(hook.main('tool_post',event,cfg),{});pop.assert_called_once()
            # Test tool_pre when user accepts blocking the redundant tool call.
            with patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'redundant_tool'}):
                # Assert tool_pre denies the duplicate Read('test.py') via permissionDecision='deny'.
                self.assertEqual(hook.main('tool_pre',event,cfg)['permissionDecision'],'deny')
            # Test tool_pre when user dismisses the redundant_tool popup.
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'redundant_tool'}):
                # Assert tool_pre returns {} so the tool execution is permitted.
                self.assertEqual(hook.main('tool_pre',event,cfg),{})
            # Test tool_pre with a different argument (path='new.py') that is not redundant.
            with patch.object(hook,'popup') as pop:
                # Assert a new file read proceeds immediately with {} and never triggers a popup.
                self.assertEqual(hook.main('tool_pre',event|{'toolArgs':{'path':'new.py'}},cfg),{});pop.assert_not_called()
    # Verify semantic similarity cutoff calibration derives thresholds from labeled data and fails closed on overlap.
    def test_cutoff_selected_from_labelled_evidence_not_constant(self):
        # Run select_cutoff on separable train/validation pairs (positives >=0.7, negatives <=0.3).
        result=select_cutoff([(0.8,True),(0.3,False)],[(0.7,True),(0.2,False)])
        # Assert the chosen candidate_threshold lies strictly above 0.3 and at or below 0.7.
        self.assertGreater(result['candidate_threshold'],0.3);self.assertLessEqual(result['candidate_threshold'],0.7)
        # Run select_cutoff when validation includes a high-scoring negative (0.5, False) violating separation.
        failed=select_cutoff([(0.8,True),(0.3,False)],[(0.7,True),(0.5,False)])
        # Assert calibration fails closed by setting candidate_threshold to None.
        self.assertIsNone(failed['candidate_threshold'])

# Allow running this test file directly via `python tests/test_nonexact_hook_paths.py`.
if __name__=='__main__':unittest.main()

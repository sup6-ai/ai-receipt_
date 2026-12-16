# ==============================================================================
# File: tests/test_dynamic_matching.py
# What this file does in our project:
#   This file contains unit/regression tests for our prompt fingerprinting,
#   cache-eligibility rules, topic extraction, and native cache reuse decisions.
# What it is responsible for:
#   It verifies that arbitrary user prompts (including random UUID strings)
#   are processed deterministically without needing live LLM providers or a
#   real database, and that the hook properly blocks or allows prompt execution
#   based on whether a cached answer reuse popup is accepted or rejected.
# ==============================================================================

"""Regression checks for arbitrary prompt content; no real provider or DB calls."""
# Import sys to modify Python's module search path, unittest for the test runner, and uuid for unique random prompt inputs.
import sys, unittest, uuid
# Import Path so we can resolve the repository root and locate the integration directory reliably across OSes.
from pathlib import Path
# Import patch from unittest.mock so we can replace network, storage, and UI popup functions with deterministic test doubles.
from unittest.mock import patch
# Add the project's integration/ folder to sys.path so we can import the local hook and caching modules directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'integration'))
# Import hook (main hook entry point), auto_cache (topic/submission tracking), and shared_cache (native reuse lookup/confirm).
import hook, auto_cache, shared_cache
# Import fingerprint (deterministic prompt hashing) and cache_eligibility (rules deciding whether a prompt can be cached).
from analysis_rules import fingerprint, cache_eligibility

# Test suite grouping dynamic prompt-matching and cache-reuse regression tests.
class DynamicMatching(unittest.TestCase):
    # Test that arbitrary, unseen prompt strings still produce valid cache eligibility, topics, and distinct fingerprints.
    def test_arbitrary_topics(self):
        # Iterate over several unrelated sample prompts, including a randomly generated UUID prompt to avoid hardcoded test bias.
        for prompt in ['Explain photosynthesis.', 'Translate hello to Japanese.', 'Describe a supply chain.', 'What is '+uuid.uuid4().hex+'?']:
            # Use subTest so each prompt is reported independently if one fails.
            with self.subTest(prompt=prompt):
                # Confirm the prompt is deemed eligible for caching and that auto_cache extracts a non-None topic label for it.
                self.assertTrue(cache_eligibility(prompt)[0]); self.assertIsNotNone(auto_cache.topic(prompt))
                # Confirm fingerprinting is deterministic (same input -> same hash) and sensitive to text changes (different suffix -> different hash).
                self.assertEqual(fingerprint(prompt),fingerprint(prompt)); self.assertNotEqual(fingerprint(prompt),fingerprint(prompt+' different'))
    # Test how hook.main handles native exact-cache hits depending on whether the user accepts or rejects the reuse popup.
    def test_native_reuse_decisions(self):
        # Build a synthetic hook configuration with caching, matching consent, auto-cache, v2 policy, and auto-share enabled.
        cfg={'url':'http://localhost:8000','token':'fixture','user':{'id':'a','org_id':'o'},'legacy':True,'cache_enabled':True,'matching_consent':True,'auto_cache':True,'cache_policy_v2':True,'auto_share_answers':True}
        # Test both possible user popup outcomes: accepting a cached answer (which requests blocking the live call) and rejecting it.
        for status in ['accepted_block_requested','rejected']:
            # Create a unique prompt string so no state leaks across iterations.
            prompt='Explain '+uuid.uuid4().hex
            # Create a unique simulated cached answer fixture that should be returned to the user on a cache hit.
            answer='Actual stored fixture answer '+uuid.uuid4().hex
            # Build the simulated prompt hook event payload with prompt text, session ID, and current working directory.
            event={'prompt':prompt,'sessionId':'fixture','cwd':str(Path.cwd())}
            # Define a fake popup callback to verify the hook passes the right finding kind, cached answer, and validation callback.
            def popup(items,*args,**kwargs):
                # Check that the first popup item is an exact_response_cache hit and the 3rd positional arg matches our fixture answer.
                self.assertEqual(items[0]['kind'],'exact_response_cache'); self.assertEqual(args[2],answer)
                # Confirm the validate_reuse callback returns True (using our mocked native_confirm) and return the simulated user decision.
                self.assertTrue(kwargs['validate_reuse']()); return {'status':status,'kind':'exact_response_cache'}
            # Patch submission tracking, shared cache lookup/confirm, backend request, and UI popup so the hook runs purely in-memory.
            with patch.object(auto_cache,'remember_submission'),patch.object(auto_cache,'discard_submission') as discard,patch.object(shared_cache,'native_lookup',return_value=answer),patch.object(shared_cache,'native_confirm',return_value=answer),patch.object(hook,'request',return_value={'findings':[]}),patch.object(hook,'popup',side_effect=popup):
                # Invoke the hook's prompt handler with our fake event and configuration.
                result=hook.main('prompt',event,cfg)
                # When the user rejects reuse, the hook should return {} (allowing the prompt to proceed) and keep the pending submission.
                if status=='rejected': self.assertEqual(result,{}); discard.assert_not_called()
                # When the user accepts reuse, the hook must set continue=False (blocking the duplicate LLM call) and discard the pending submission.
                else: self.assertIs(result['continue'],False); discard.assert_called_once()
# Allow running this test file directly via `python test_dynamic_matching.py`.
if __name__=='__main__': unittest.main()

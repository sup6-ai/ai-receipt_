# ==============================================================================
# File: tests/test_native_shared_reuse.py
# Purpose: Unit tests for native shared-cache reuse blocking in hook.main() and
#          eligibility/publication checks in shared_cache.native_publish().
# Responsibility: Verify legacy and modern prompt-block decisions, cache
#                 confirmation/revocation, fingerprint-only no-popup behavior,
#                 publication approval/opt-out, account-switch guards, and
#                 rejection of prompts carrying private file attachments.
# ==============================================================================

# Import sys, unittest, and tempfile for module path setup, test assertions, and temporary HOME isolation.
import sys, unittest, tempfile
# Import Path to compute the integration directory path and current working directory.
from pathlib import Path
# Import patch to stub shared_cache lookups, HTTP requests, config loading, and UI popups.
from unittest.mock import patch
# Prepend integration/ onto sys.path so hook, shared_cache, and auto_cache can be imported directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
# Import the modules under test: IDE hook entrypoint, shared cache client, and local auto-cache module.
import hook, shared_cache, auto_cache

# Test suite verifying native shared-answer lookup, reuse confirmation, and safe publication gates.
class NativeReuse(unittest.TestCase):
    # Set up test configuration, an isolated temporary HOME for auto_cache, and a sample prompt event.
    def setUp(self):
        # Configure a user session with caching, matching consent, policy v2, and auto-sharing enabled.
        self.cfg={'url':'http://localhost:8000','token':'test','user':{'id':'a','org_id':'o'},'legacy':True,'cache_enabled':True,'matching_consent':True,'auto_cache':True,'cache_policy_v2':True,'auto_share_answers':True}
        # Create a temporary directory and register automatic cleanup after each test completes.
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        # Redirect auto_cache.HOME to the temp directory so tests never read or write the developer's home directory.
        h=patch.object(auto_cache,'HOME',Path(tmp.name));h.start();self.addCleanup(h.stop)
        # Define a baseline prompt hook event with prompt text, session ID, and current working directory.
        self.event={'prompt':'What is Python?','sessionId':'test','cwd':str(Path.cwd())}
    # Helper driving hook.main('prompt', ...) with mocked lookup, confirmation, analysis findings, and popup validation.
    def run_prompt(self, answer, status, legacy=True, confirmed=True):
        # Copy base config with the requested legacy-mode flag.
        cfg=dict(self.cfg,legacy=legacy)
        # Mock popup callback verifying the finding kind, presented answer, and validate_reuse() gate.
        def popup(items,*args,**kwargs):
            # Confirm the popup was asked specifically about an exact_response_cache match.
            self.assertEqual(items[0]['kind'],'exact_response_cache')
            # Confirm the third positional argument passed to popup is the cached answer text.
            self.assertEqual(args[2],answer)
            # If the user chose an accept status, run validate_reuse(); reject if server confirmation fails.
            if status in ('accepted_block_requested','accepted_manual') and not kwargs['validate_reuse']():
                # Return a rejected response when server-side reuse confirmation was revoked or unavailable.
                return {'status':'rejected','kind':'exact_response_cache'}
            # Otherwise return the simulated user decision status for the exact_response_cache item.
            return {'status':status,'kind':'exact_response_cache'}
        # Patch lookup, confirmation, /api/analyse response, and popup, then invoke hook.main('prompt', ...).
        with patch.object(hook.shared_cache,'native_lookup',return_value=answer), patch.object(hook.shared_cache,'native_confirm',return_value=answer if confirmed else None), patch.object(hook,'request',return_value={'findings':[{'kind':'exact_repetition'}]}), patch.object(hook,'popup',side_effect=popup) as pop:
            # Execute the prompt hook with the constructed event and config.
            out=hook.main('prompt',self.event,cfg)
            # When no plaintext answer is available (fingerprint-only hit), ensure popup was never displayed.
            if not answer: pop.assert_not_called()
            # Return the hook output dictionary to the calling test method.
            return out
    # Verify legacy mode returns decision='block' when user accepts reuse.
    def test_accept_legacy(self): self.assertEqual(self.run_prompt('Actual answer','accepted_block_requested')['decision'],'block')
    # Verify rejecting the reuse popup returns an empty dict so the prompt proceeds normally.
    def test_reject_unchanged(self): self.assertEqual(self.run_prompt('Actual answer','rejected'),{})
    # Verify failed server-side confirmation (confirmed=False) cancels blocking even if popup accepted.
    def test_revoked(self): self.assertEqual(self.run_prompt('Actual answer','accepted_block_requested',confirmed=False),{})
    # Verify modern mode (legacy=False) also returns decision='block' when accepted_manual passes validation.
    def test_modern_returns_block_decision(self): self.assertEqual(self.run_prompt('Actual answer','accepted_manual',legacy=False)['decision'],'block')
    # Verify a None answer (fingerprint-only match) suppresses the popup and returns {}.
    def test_fingerprint_only_no_popup(self): self.assertEqual(self.run_prompt(None,'rejected'),{})
    # Verify native_publish() aborts without making a network request if the review callback returns False.
    def test_denied_publication(self):
        # Patch shared_cache.request and assert denial from review() prevents /api/hooks/publish from being called.
        with patch.object(shared_cache,'request') as req:
            # Call native_publish with a rejecting review lambda and verify False return and zero HTTP calls.
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event,review=lambda *a:False));req.assert_not_called()
    # Verify native_publish() posts the prompt/answer to /api/hooks/publish when permitted and config matches.
    def test_approved_publication(self):
        # Mock shared_cache.request and shared_cache.load (returning matching token/config).
        with patch.object(shared_cache,'request',return_value={'id':'approved'}) as req, patch.object(shared_cache,'load',return_value=self.cfg):
            # Confirm native_publish returns True when the server approves publication.
            self.assertTrue(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event))
            # Verify the endpoint path is /api/hooks/publish and the payload carries the exact answer string.
            self.assertEqual(req.call_args.args[0],'/api/hooks/publish'); self.assertEqual(req.call_args.args[1]['answer'],'Actual answer')
    # Verify account-level auto_share_answers=True publishes without triggering an interactive review_publication popup.
    def test_no_dialog_for_account_approved_sharing(self):
        # Make review_publication raise AssertionError if called, proving no dialog interrupts account-approved sharing.
        with patch.object(shared_cache,'request',return_value={'id':'approved'}) as req, patch.object(shared_cache,'load',return_value=self.cfg), patch.object(shared_cache,'review_publication',side_effect=AssertionError('unexpected approval popup')):
            # Confirm native_publish succeeds silently via one HTTP call.
            self.assertTrue(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event))
            # Assert the publish HTTP call ran exactly once.
            req.assert_called_once()
    # Verify disabling auto_share_answers prevents automatic publication and sends no HTTP request.
    def test_disabled_account_approval(self):
        # Patch shared_cache.request to ensure no network call occurs when auto_share_answers is False.
        with patch.object(shared_cache,'request') as req:
            # Assert native_publish returns False and never invokes request.
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg|{'auto_share_answers':False},self.event));req.assert_not_called()
    # Verify native_publish() aborts if the active account token changed since the prompt started.
    def test_account_switch(self):
        # Mock shared_cache.load returning a different auth token to simulate an account switch mid-turn.
        with patch.object(shared_cache,'load',return_value=self.cfg|{'token':'new-token'}), patch.object(shared_cache,'request') as req:
            # Assert native_publish refuses to publish under the stale token and makes no HTTP call.
            self.assertFalse(shared_cache.native_publish('What is Python?','Actual answer',self.cfg,self.event));req.assert_not_called()
    # Verify prompts carrying local file attachments are marked ineligible for shared-cache reuse/publication.
    def test_context_attachments_rejected(self): self.assertFalse(shared_cache.native_eligible('What is Python?',self.cfg,dict(self.event,attachments=['private.py'])))
# Allow running this test suite directly via `python tests/test_native_shared_reuse.py`.
if __name__=='__main__':unittest.main()

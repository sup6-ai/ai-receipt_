# ==============================================================================
# File: tests/test_account_preferences.py
# What this file does in our project:
#   Unit tests for account-level consent and preference updates handled by
#   integration/extension_bridge.py.
# What it is responsible for:
#   1. Confirming that enabling cache, matching, and auto-share persists the
#      expected policy flags without leaking the bearer token in the response.
#   2. Ensuring auto-sharing stays disabled when either cache or matching is off,
#      or when the user cancels the consent dialog.
#   3. Verifying relay-key pairing checks and resetting permissions when switching
#      to a different user account.
# ==============================================================================
"""One-time account-level consent tests; no actual device configuration touched."""
# Import sys for modifying module search paths, tempfile for isolated test dirs, and unittest for test assertions.
import sys, tempfile, unittest
# Import Path to compute the integration/ directory location cleanly.
from pathlib import Path
# Import patch to mock config loading, HTTP /api/me verification, and config saving.
from unittest.mock import patch
# Add integration/ to sys.path so we can import extension_bridge directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
# Import extension_bridge (aliased as bridge), which manages pairing and consent persistence for the VS Code extension.
import extension_bridge as bridge

# Test suite validating preference transitions and account-isolation safeguards.
class Preferences(unittest.TestCase):
    # Prepare a baseline device configuration with all sharing/consent flags initially False.
    def setUp(self):
        # Simulated paired device config with relay key 'relay-a' and all optional sharing disabled.
        self.cfg={'url':'http://localhost:8000','token':'token-a','user':{'id':'a','org_id':'org','session_kind':'device'},'relay_key':'relay-a','cache_enabled':False,'matching_consent':False,'auto_share_answers':False}
    # Helper that runs bridge.main('preferences', data) with mocked load/request/save and returns (result, saved_cfg).
    def apply(self, data):
        # Patch config load, /api/me identity check, and config save so no real disk or network I/O happens.
        with patch.object(bridge,'load',return_value=self.cfg.copy()),patch.object(bridge,'request',return_value=self.cfg['user']),patch.object(bridge,'save') as saved:
            # Execute the 'preferences' bridge command with the supplied payload.
            result=bridge.main('preferences',data)
            # Return both the command's sanitized JSON output and the full config dict passed to save().
            return result,saved.call_args.args[0]
    # Verify that opting into cache, matching, and autoShare enables all corresponding policy keys and redacts the token.
    def test_confirm_selected_defaults(self):
        # Apply full opt-in preferences matching the active relay key.
        result,cfg=self.apply({'expected_relay_key':'relay-a','cache':True,'matching':True,'autoShare':True})
        # Check that all six policy and consent flags are set to True in the saved config.
        for key in ('cache_enabled','auto_cache','cache_policy_v2','matching_consent','auto_share_answers','answer_policy_v3'):
            self.assertTrue(cfg[key])
        # Verify the returned status confirms autoShare=True while stripping sensitive credentials like 'token'.
        self.assertTrue(result['autoShare'])
        self.assertNotIn('token',result)
    # Verify that auto_share_answers cannot be enabled unless BOTH cache and matching are enabled.
    def test_disable_matching_or_cache(self):
        # Test both combinations where one prerequisite (matching or cache) is False even if autoShare=True is sent.
        for cache,matching in [(True,False),(False,True)]:
            # Apply the partial preferences payload.
            _,cfg=self.apply({'expected_relay_key':'relay-a','cache':cache,'matching':matching,'autoShare':True})
            # Auto-sharing answers must remain False because both cache and matching are required.
            self.assertFalse(cfg['auto_share_answers'])
    # Verify that cancelling the preference prompt marks policy v3 acknowledged without turning on auto-sharing.
    def test_cancel_does_not_grant_sharing(self):
        # Simulate user dismissing/cancelling the consent prompt.
        _,cfg=self.apply({'expected_relay_key':'relay-a','cancelled':True})
        # Policy prompt flag becomes True (user saw it), while auto_share_answers remains safely False.
        self.assertTrue(cfg['answer_policy_v3'])
        self.assertFalse(cfg['auto_share_answers'])
    # Verify that a stale/mismatched relay key is rejected with ValueError and never overwrites saved config.
    def test_wrong_pairing_cannot_apply(self):
        # Mock load and save to verify save() is never called on pairing mismatch.
        with patch.object(bridge,'load',return_value=self.cfg),patch.object(bridge,'save') as saved:
            # Passing 'relay-b' when device has 'relay-a' must raise ValueError.
            with self.assertRaises(ValueError):
                bridge.main('preferences',{'expected_relay_key':'relay-b','autoShare':True})
            # Ensure no configuration changes were persisted.
            saved.assert_not_called()
    # Verify that logging in with a different user's token resets prior sharing permissions instead of inheriting them.
    def test_other_account_does_not_inherit_permission(self):
        # Start from a previous user's fully opted-in device configuration.
        old=self.cfg|{'cache_enabled':True,'auto_cache':True,'cache_policy_v2':True,'matching_consent':True,'auto_share_answers':True,'answer_policy_v3':True}
        # Create a temporary dummy config file so bridge.save flow detects an existing config file.
        with tempfile.TemporaryDirectory() as tmp:
            # Create the temporary device.json file path.
            f=Path(tmp)/'device.json'
            f.touch()
            # Define a different user account ('b') returned by /api/me for the new token.
            new={'id':'b','org_id':'org','session_kind':'device'}
            # Save the new account's token and verify its config does not inherit user 'a's sharing permissions.
            with patch.object(bridge,'CONFIG',f),patch.object(bridge,'load',return_value=old),patch.object(bridge,'request',return_value=new),patch.object(bridge,'save') as saved:
                # Run the 'save' bridge command with user 'b's token.
                bridge.main('save',{'url':old['url'],'token':'token-b'})
                # Inspect the config dict written for user 'b'.
                cfg=saved.call_args.args[0]
                # Both auto_share_answers and answer_policy_v3 must be reset to False for the new account.
                self.assertFalse(cfg['auto_share_answers'])
                self.assertFalse(cfg['answer_policy_v3'])

# Standard unittest entry point when executed directly.
if __name__=='__main__':
    unittest.main()

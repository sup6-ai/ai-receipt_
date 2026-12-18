"""One-time account-level consent tests; no actual device configuration touched."""
import sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'integration'))
import extension_bridge as bridge

class Preferences(unittest.TestCase):
    def setUp(self):
        self.cfg={'url':'http://localhost:8000','token':'token-a','user':{'id':'a','org_id':'org','session_kind':'device'},'relay_key':'relay-a','cache_enabled':False,'matching_consent':False,'auto_share_answers':False}
    def apply(self, data):
        with patch.object(bridge,'load',return_value=self.cfg.copy()),patch.object(bridge,'request',return_value=self.cfg['user']),patch.object(bridge,'save') as saved:
            result=bridge.main('preferences',data)
            return result,saved.call_args.args[0]
    def test_confirm_selected_defaults(self):
        result,cfg=self.apply({'expected_relay_key':'relay-a','cache':True,'matching':True,'autoShare':True})
        for key in ('cache_enabled','auto_cache','cache_policy_v2','matching_consent','auto_share_answers','answer_policy_v3'):
            self.assertTrue(cfg[key])
        self.assertTrue(result['autoShare']);self.assertNotIn('token',result)
    def test_disable_matching_or_cache(self):
        for cache,matching in [(True,False),(False,True)]:
            _,cfg=self.apply({'expected_relay_key':'relay-a','cache':cache,'matching':matching,'autoShare':True})
            self.assertFalse(cfg['auto_share_answers'])
    def test_cancel_does_not_grant_sharing(self):
        _,cfg=self.apply({'expected_relay_key':'relay-a','cancelled':True})
        self.assertTrue(cfg['answer_policy_v3']);self.assertFalse(cfg['auto_share_answers'])
    def test_wrong_pairing_cannot_apply(self):
        with patch.object(bridge,'load',return_value=self.cfg),patch.object(bridge,'save') as saved:
            with self.assertRaises(ValueError):bridge.main('preferences',{'expected_relay_key':'relay-b','autoShare':True})
            saved.assert_not_called()
    def test_other_account_does_not_inherit_permission(self):
        old=self.cfg|{'cache_enabled':True,'auto_cache':True,'cache_policy_v2':True,'matching_consent':True,'auto_share_answers':True,'answer_policy_v3':True}
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'device.json';f.touch()
            new={'id':'b','org_id':'org','session_kind':'device'}
            with patch.object(bridge,'CONFIG',f),patch.object(bridge,'load',return_value=old),patch.object(bridge,'request',return_value=new),patch.object(bridge,'save') as saved:
                bridge.main('save',{'url':old['url'],'token':'token-b'})
                cfg=saved.call_args.args[0]
                self.assertFalse(cfg['auto_share_answers']);self.assertFalse(cfg['answer_policy_v3'])

if __name__=='__main__':unittest.main()

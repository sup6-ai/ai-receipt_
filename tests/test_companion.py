import sys,unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'integration'))
from client import validate_url
from features import features,shorten
from install_hooks import install
from jsonc import jsonc
import hook,local_cache

class CompanionTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(validate_url('https://receipt.example.com/'),'https://receipt.example.com');self.assertEqual(validate_url('http://localhost:8000'),'http://localhost:8000')
        for u in ('http://receipt.example.com','https://receipt.example.com/path','https://user:pw@receipt.example.com','file:///tmp'):
            with self.assertRaises(ValueError):validate_url(u)
    def test_hook_install(self):
        with tempfile.TemporaryDirectory() as d:
            path=install(d);cfg=json.loads(path.read_text());self.assertIn('userPromptSubmitted',cfg['hooks']);self.assertIn('preToolUse',cfg['hooks']);self.assertEqual(install(d),path)
            with self.assertRaises(ValueError):install(d,True)
        with tempfile.TemporaryDirectory() as d:
            cfg=json.loads(install(d,False,True).read_text());self.assertIn('userPromptTransformed',cfg['hooks']);self.assertIn('reuse_prompt',cfg['hooks']['userPromptSubmitted'][0]['powershell'])
    def test_jsonc(self):self.assertEqual(jsonc('{"url":"https://example.com",//comment\n"a":true,}'),{'url':'https://example.com','a':True})
    def test_no_raw_metadata(self):
        p='Can you please explain binary search';m,q=features(p,'session',proposal='explain binary search');self.assertNotIn(p,json.dumps(m));self.assertEqual(q,'explain binary search');self.assertEqual(len(m['embedding']),256)
    def test_cache_expiry_scope_and_eligibility(self):
        import os,base64
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        vault=AESGCM(AESGCM.generate_key(bit_length=256))
        def seal(value):
            nonce=os.urandom(12);return base64.b64encode(nonce+vault.encrypt(nonce,value.encode(),None)).decode()
        def unseal(value):
            raw=base64.b64decode(value);return vault.decrypt(raw[:12],raw[12:],None).decode()
        with tempfile.TemporaryDirectory() as d,patch.object(local_cache,'HOME',Path(d)),patch.object(local_cache,'cache_supported',return_value=True),patch.object(local_cache,'seal',side_effect=seal),patch.object(local_cache,'unseal',side_effect=unseal):
            self.assertTrue(local_cache.remember('Explain binary search','m','Approved response','u'))
            self.assertEqual(local_cache.lookup('Explain binary search','m','u'),('Approved response',None));self.assertEqual(local_cache.lookup('Explain binary search','m','other'),(None,None))
            with self.assertRaises(ValueError):local_cache.remember('password=abcdefg','m','answer','u')
            with patch.dict(os.environ,{'AI_RECEIPT_LOCAL_CACHE_TTL_SECONDS':'1'}),patch.object(local_cache.time,'time',return_value=100):
                self.assertTrue(local_cache.remember('What is the weather?','m','Prior answer; review freshness','u'))
            self.assertEqual(local_cache.lookup('What is the weather?','m','u'),(None,None))
            with local_cache.closing(local_cache.db()) as c,c:c.execute('UPDATE protected_answers SET expiry=0')
            self.assertEqual(local_cache.lookup('Explain binary search','m','u'),(None,None))
    def test_hook_decision_paths(self):
        cfg={'user':{'id':'u'},'legacy':True};payload={'prompt':'Can you please explain binary search','session_id':'s'};calls=[]
        def req(path,data,config,timeout):
            calls.append((path,data));return {'findings':[{'id':'1','kind':'prompt_compression','reason':'test'}]} if path=='/api/analyse' else {'updated':1}
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'prompt_compression'}):
            self.assertEqual(hook.main('prompt',payload,cfg),{})
        self.assertNotIn(payload['prompt'],json.dumps(calls));cfg['legacy']=False
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_transform_requested','kind':'prompt_compression'}):
            self.assertEqual(hook.main('transform',payload|{'transformedPrompt':payload['prompt']},cfg),{'modifiedTransformedPrompt':'explain binary search'})
            self.assertEqual(hook.main('transform',payload|{'transformedPrompt':'context + '+payload['prompt']},cfg),{})
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_manual','kind':'prompt_compression'}):self.assertEqual(hook.main('prompt',payload,cfg),{})

if __name__=='__main__':unittest.main()

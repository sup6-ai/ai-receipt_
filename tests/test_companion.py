# ==============================================================================
# File: tests/test_companion.py
# What this file does in our project:
#   Core unit test suite for the local IDE companion modules under integration/
#   (client, features, install_hooks, jsonc, hook, and local_cache).
# What it is responsible for:
#   1. Verifying strict backend URL validation (HTTPS or localhost only, no paths/creds).
#   2. Testing Copilot hook installation in legacy vs transform modes and JSONC parsing.
#   3. Confirming privacy-preserving feature extraction (256-dim embeddings, no raw prompt
#      leakage), encrypted local cache scoping/expiry/secret rejection, and hook decision paths.
# ==============================================================================
# Import standard-library modules for sys.path setup, unittest assertions, temp dirs, and JSON encoding.
import sys,unittest,tempfile,json
# Import Path for clean filesystem path operations.
from pathlib import Path
# Import patch to isolate local_cache encryption/storage, time, and hook UI/API calls.
from unittest.mock import patch
# Compute the repository root directory (parent of tests/) and prepend integration/ to sys.path.
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'integration'))
# Import validate_url to test allowed/disallowed backend server URLs.
from client import validate_url
# Import features() and shorten() for prompt metadata extraction and compression tests.
from features import features,shorten
# Import install() from install_hooks to test hook file generation inside a workspace.
from install_hooks import install
# Import jsonc() parser that strips // comments and trailing commas from VS Code JSONC files.
from jsonc import jsonc
# Import hook dispatcher and encrypted local_cache module for cache & decision-path tests.
import hook,local_cache

# Unit test suite covering companion utilities, privacy guarantees, local cache, and hook decisions.
class CompanionTests(unittest.TestCase):
    # Verify validate_url() accepts clean HTTPS or localhost origins and rejects insecure or malformed URLs.
    def test_url_validation(self):
        # Trailing slashes are normalized away; HTTPS and http://localhost are allowed.
        self.assertEqual(validate_url('https://receipt.example.com/'),'https://receipt.example.com')
        self.assertEqual(validate_url('http://localhost:8000'),'http://localhost:8000')
        # Plain HTTP to non-localhost, URLs with paths, embedded credentials, or file:// schemes must raise ValueError.
        for u in ('http://receipt.example.com','https://receipt.example.com/path','https://user:pw@receipt.example.com','file:///tmp'):
            with self.assertRaises(ValueError):
                validate_url(u)
    # Verify hook installer generates expected VS Code hook files, prevents accidental overwrite, and supports transform mode.
    def test_hook_install(self):
        # Test default legacy hook installation and idempotent re-run vs conflict protection.
        with tempfile.TemporaryDirectory() as d:
            # Install default hooks and read the generated JSON config.
            path=install(d)
            cfg=json.loads(path.read_text())
            # Default install registers userPromptSubmitted and preToolUse hooks.
            self.assertIn('userPromptSubmitted',cfg['hooks'])
            self.assertIn('preToolUse',cfg['hooks'])
            # Re-running with the same options is idempotent and returns the same file path.
            self.assertEqual(install(d),path)
            # Attempting to overwrite with a conflicting mode (replace=True/transform flag) without allowance raises ValueError.
            with self.assertRaises(ValueError):
                install(d,True)
        # Test transform-mode installation in a fresh workspace directory.
        with tempfile.TemporaryDirectory() as d:
            # Install with transform mode enabled (3rd argument True).
            cfg=json.loads(install(d,False,True).read_text())
            # Transform mode registers userPromptTransformed instead of userPromptSubmitted.
            self.assertIn('userPromptTransformed',cfg['hooks'])
            self.assertNotIn('userPromptSubmitted',cfg['hooks'])
    # Verify our JSONC parser handles single-line // comments and trailing commas found in VS Code settings.
    def test_jsonc(self):
        self.assertEqual(jsonc('{"url":"https://example.com",//comment\n"a":true,}'),{'url':'https://example.com','a':True})
    # Verify features() produces a 256-dim embedding and proposal without leaking the raw prompt text into metadata.
    def test_no_raw_metadata(self):
        # Verbose prompt whose raw text must never appear in the serialized metadata payload.
        p='Can you please explain binary search'
        # Extract metadata features and shortened proposal string.
        m,q=features(p,'session',proposal='explain binary search')
        # Ensure the raw prompt string is absent from the JSON-serialized metadata sent to the backend.
        self.assertNotIn(p,json.dumps(m))
        # Confirm the returned proposal matches our compressed version.
        self.assertEqual(q,'explain binary search')
        # Confirm the privacy-preserving embedding vector has fixed length 256.
        self.assertEqual(len(m['embedding']),256)
    # Verify local_cache enforces user scoping, rejects secrets, honors TTL expiry, and respects expired DB rows.
    def test_cache_expiry_scope_and_eligibility(self):
        # Import OS/base64 and AESGCM locally for an in-memory authenticated encryption test shim.
        import os,base64
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        # Create a 256-bit AES-GCM vault to substitute for Windows DPAPI during cross-platform tests.
        vault=AESGCM(AESGCM.generate_key(bit_length=256))
        # Encrypt UTF-8 answer text with a random 12-byte nonce and base64-encode.
        def seal(value):
            nonce=os.urandom(12)
            return base64.b64encode(nonce+vault.encrypt(nonce,value.encode(),None)).decode()
        # Decode base64, extract the 12-byte nonce, and decrypt the cached answer.
        def unseal(value):
            raw=base64.b64decode(value)
            return vault.decrypt(raw[:12],raw[12:],None).decode()
        # Isolate local_cache storage to a temp folder and patch seal/unseal + cache_supported.
        with tempfile.TemporaryDirectory() as d,patch.object(local_cache,'HOME',Path(d)),patch.object(local_cache,'cache_supported',return_value=True),patch.object(local_cache,'seal',side_effect=seal),patch.object(local_cache,'unseal',side_effect=unseal):
            # Store an eligible prompt/answer pair for user 'u'.
            self.assertTrue(local_cache.remember('Explain binary search','m','Approved response','u'))
            # User 'u' gets a cache hit; user 'other' is isolated and gets a miss.
            self.assertEqual(local_cache.lookup('Explain binary search','m','u'),('Approved response',None))
            self.assertEqual(local_cache.lookup('Explain binary search','m','other'),(None,None))
            # Prompts containing secrets like 'password=...' must be rejected with ValueError.
            with self.assertRaises(ValueError):
                local_cache.remember('password=abcdefg','m','answer','u')
            # Store a time-sensitive query under a 1-second TTL at mock timestamp 100.
            with patch.dict(os.environ,{'AI_RECEIPT_LOCAL_CACHE_TTL_SECONDS':'1'}),patch.object(local_cache.time,'time',return_value=100):
                self.assertTrue(local_cache.remember('What is the weather?','m','Prior answer; review freshness','u'))
            # Once real time is past t=101, the expired weather entry must no longer be returned.
            self.assertEqual(local_cache.lookup('What is the weather?','m','u'),(None,None))
            # Force-expire all SQLite rows by setting expiry=0 and verify lookup returns a miss.
            with local_cache.closing(local_cache.db()) as c,c:
                c.execute('UPDATE protected_answers SET expiry=0')
            self.assertEqual(local_cache.lookup('Explain binary search','m','u'),(None,None))
    # Verify hook.main() behavior across legacy block, modern transform rewrite, and manual accept without leaking raw prompt.
    def test_hook_decision_paths(self):
        # Start in legacy mode for user 'u' with a verbose prompt payload.
        cfg={'user':{'id':'u'},'legacy':True}
        payload={'prompt':'Can you please explain binary search','session_id':'s'}
        # Record every outbound API call to ensure raw prompt text is never transmitted.
        calls=[]
        # Stub HTTP helper returning a prompt_compression finding on /api/analyse and ack on /api/decision.
        def req(path,data,config,timeout):
            calls.append((path,data))
            return {'findings':[{'id':'1','kind':'prompt_compression','reason':'test'}]} if path=='/api/analyse' else {'updated':1}
        # In legacy mode, accepting a prompt_compression proposal returns decision='block' so user can paste the shorter prompt.
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'prompt_compression'}):
            self.assertEqual(hook.main('prompt',payload,cfg)['decision'],'block')
        # Verify the raw prompt string never appeared in any outbound API JSON payload.
        self.assertNotIn(payload['prompt'],json.dumps(calls))
        # Switch to modern transform mode (legacy=False).
        cfg['legacy']=False
        # In transform mode, accepting returns modifiedTransformedPrompt when prompt wasn't already altered by another hook.
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_transform_requested','kind':'prompt_compression'}):
            self.assertEqual(hook.main('transform',payload|{'transformedPrompt':payload['prompt']},cfg),{'modifiedTransformedPrompt':'explain binary search'})
            # If an upstream extension already modified transformedPrompt, our hook stays hands-off and returns {}.
            self.assertEqual(hook.main('transform',payload|{'transformedPrompt':'context + '+payload['prompt']},cfg),{})
        # When user chooses manual acceptance, hook does not block or rewrite the prompt.
        with patch.object(hook,'caveman_proposal',return_value=('explain binary search',['caveman'])),patch.object(hook,'request',side_effect=req),patch.object(hook,'popup',return_value={'status':'accepted_manual','kind':'prompt_compression'}):
            self.assertEqual(hook.main('prompt',payload,cfg),{})

# Standard unittest entry point when executed directly.
if __name__=='__main__':
    unittest.main()

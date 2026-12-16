# ==============================================================================
# File: tests/test_auto_cache.py
# What this file does in our project:
#   Unit and integration tests for the local encrypted answer-cache pipeline
#   across integration/auto_cache.py, integration/local_cache.py, and hook.py.
# What it is responsible for:
#   1. Verifying that completed Copilot chat transcripts are captured locally
#      and reused only for matching user/workspace/consent scopes.
#   2. Testing privacy and quality filters: rejecting multi-turn or tool-using
#      turns for shared cache, rejecting secrets/passwords, and honoring opt-outs.
#   3. Verifying AES-GCM encryption at rest in SQLite and end-to-end hook
#      decision behavior without sending raw answers to the backend server.
# ==============================================================================
# Import standard-library modules for JSON transcripts, env vars, sys.path, temp dirs, and unittest.
import json, os, sys, tempfile, unittest
# Import Path for building OS-independent fixture and workspace paths.
from pathlib import Path
# Import patch to isolate HOME directories, encryption adapters, config loaders, and popups.
from unittest.mock import patch
# Resolve the repository root directory (parent of tests/).
ROOT = Path(__file__).resolve().parents[1]
# Add integration/ to sys.path so we can import the companion cache and hook modules.
sys.path.insert(0, str(ROOT/'integration'))
# Import the modules under test: auto-capture logic, hook dispatcher, encrypted SQLite cache, and HTTP client.
import auto_cache, hook, local_cache, client

# Test suite covering local transcript capture, encryption, privacy guards, and hook reuse.
class CacheFlowTests(unittest.TestCase):
    # Provision a temporary workspace, mock Copilot transcript file, and an in-memory AES-GCM encryption adapter.
    def setUp(self):
        # Create an isolated temporary directory and register automatic cleanup after each test.
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Store the root temp directory as a Path object.
        self.root = Path(self.tmp.name)
        # Simulated paired device config for member-a in org-a with auto_cache and cache_policy_v2 enabled.
        self.cfg = {'url':'http://localhost:8000','token':'paired-test','user':{'id':'member-a','org_id':'org-a'},'legacy':True,'cache_enabled':True,'auto_cache':True,'cache_policy_v2':True}
        # Build a realistic VS Code Copilot Chat transcript path under mock APPDATA workspaceStorage.
        self.path = self.root/'Code'/'User'/'workspaceStorage'/'x'/'GitHub.copilot-chat'/'transcripts'/'session-a.jsonl'
        # Ensure all parent directories for the transcript exist.
        self.path.parent.mkdir(parents=True)
        # Standard hook payload pointing to a temp repo cwd, session ID, transcript path, and user prompt.
        self.payload = {'cwd':str(self.root/'repo'),'session_id':'session-a','transcript_path':str(self.path),'prompt':'Explain binary search'}
        # Default JSONL transcript events representing a clean single-turn prompt and assistant answer.
        self.entries = [
            {'type':'session.start','data':{'version':1,'sessionId':'session-a'}},
            {'type':'user.message','data':{'content':'Explain binary search','attachments':[]}},
            {'type':'assistant.turn_start','data':{'turnId':'t'}},
            {'type':'assistant.message','data':{'content':'Binary search halves a sorted search range.','toolRequests':[]}},
            {'type':'assistant.turn_end','data':{'turnId':'t'}}]
        # Write the initial transcript entries to disk.
        self.write()
        # DPAPI is Windows-only. Exercise real authenticated encryption with a
        # temporary test-vault adapter; live DPAPI is verified on Windows.
        # Import base64 to encode/decode ciphertext blobs just like the DPAPI wrapper does.
        import base64
        # Import AESGCM authenticated encryption so local_cache still runs real encryption in tests.
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        # Generate an ephemeral 256-bit AES-GCM key scoped to this single test run.
        vault=AESGCM(AESGCM.generate_key(bit_length=256))
        # Test replacement for local_cache.seal: prepend a random 12-byte nonce, encrypt UTF-8 bytes, and base64-encode.
        def seal(value):
            nonce=os.urandom(12)
            return base64.b64encode(nonce+vault.encrypt(nonce,value.encode(),None)).decode()
        # Test replacement for local_cache.unseal: base64-decode, split nonce vs ciphertext, and decrypt.
        def unseal(value):
            data=base64.b64decode(value)
            return vault.decrypt(data[:12],data[12:],None).decode()
        # Patch device/cache HOME paths, config loaders, API identity check, APPDATA, and seal/unseal helpers.
        for p in (patch.object(auto_cache,'HOME',self.root/'device'),patch.object(client,'load',return_value=self.cfg),patch.object(hook,'load',return_value=self.cfg),patch.object(client,'request',return_value=self.cfg['user']),patch.dict(os.environ, {'APPDATA':str(self.root)}), patch.object(local_cache,'HOME',self.root/'cache'),patch.object(local_cache,'cache_supported',return_value=True),patch.object(local_cache,'seal',side_effect=seal),patch.object(local_cache,'unseal',side_effect=unseal)):
            p.start()
            self.addCleanup(p.stop)
    # Helper to serialize self.entries into newline-delimited JSON in the mock transcript file.
    def write(self):
        self.path.write_text('\n'.join(json.dumps(x) for x in self.entries),encoding='utf-8')
    # Helper that records prompt submission (just like userPromptSubmitted) and then runs stop-time capture.
    def capture(self,cfg=None,payload=None):
        # Fall back to the default test config and payload when custom ones aren't passed.
        cfg=cfg or self.cfg
        payload=payload or self.payload
        # Remember the submitted prompt first so capture() can bind the stop turn to the active user/session.
        auto_cache.remember_submission(cfg,payload,self.entries[1]['data']['content'])
        # Extract the completed turn from the transcript and store it in local_cache.
        return auto_cache.capture(cfg,payload)
    # Verify basic happy-path capture and subsequent exact prompt lookup hit.
    def test_capture_and_hit(self):
        # Capturing the clean single-turn transcript should succeed.
        self.assertTrue(self.capture())
        # Looking up the exact prompt under the same user and cwd returns the cached answer (and no warning note).
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.payload['prompt']),('Binary search halves a sorted search range.',None))
    # Verify that cached answers are isolated by user ID, auto_cache consent flag, and workspace directory (cwd).
    def test_scope_and_consent(self):
        # Populate the local cache for member-a and self.root/'repo'.
        self.assertTrue(self.capture())
        # Different user, auto_cache=False, or a different workspace cwd must all miss.
        for cfg,payload in [(self.cfg|{'user':{'id':'member-b'}}, self.payload), (self.cfg|{'auto_cache':False},self.payload),(self.cfg,self.payload|{'cwd':str(self.root/'other')})]:
            self.assertEqual(auto_cache.find(cfg,payload,self.payload['prompt']),(None,None))
    # Verify that attached files are permitted for private local capture, while tool calls or sharing attached turns are blocked.
    def test_private_attachments_allowed_but_tools_and_shared_attachments_rejected(self):
        # The previously delivered attachment fix is part of the working baseline.
        # Add an attachment to the user message: private local capture still succeeds.
        self.entries[1]['data']['attachments']=['file']
        self.write()
        self.assertTrue(self.capture())
        # However, read_turn(..., latest=False) for team sharing rejects turns that had file attachments.
        self.assertIsNone(auto_cache.read_turn(self.payload, latest=False))
        # Clear attachments and add a toolRequest on the assistant message; tool-dependent answers must not be cached.
        self.entries[1]['data']['attachments']=[]
        self.entries[3]['data']['toolRequests']=[{'toolName':'read'}]
        self.write()
        self.assertFalse(self.capture())
    # Verify that an incomplete/multi-turn transcript ending in an unanswered user message is not captured.
    def test_multiturn_rejected(self):
        # Append a trailing user message with no assistant reply; capture must return False.
        self.entries.append(self.entries[1])
        self.write()
        self.assertFalse(self.capture())
    # Verify topic classification allows workspace-free general questions and blocks secrets like passwords.
    def test_sensitive_and_context_prompt_rejected(self):
        # Phrases like "in my file" still produce a normalized topic when non-sensitive.
        self.assertIsNotNone(auto_cache.topic('Explain binary search in my file'))
        # Prompts containing secret patterns (password=...) must be rejected (topic returns None).
        self.assertIsNone(auto_cache.topic('password=abcdefg'))
        # Answers containing secret patterns must also be blocked from capture.
        self.entries[3]['data']['content']='password=abcdefg'
        self.write()
        self.assertFalse(self.capture())
    # Verify that in a multi-turn session, private capture saves the latest completed text turn while team sharing stays None.
    def test_latest_completed_text_turn(self):
        # Define a follow-up prompt and response added after the initial turn.
        prompt='Describe orbital resonance in planetary systems.'
        answer='Orbital resonance occurs when orbital periods have a small integer ratio.'
        # Append the second completed turn to the transcript JSONL.
        self.entries += [{'type':'user.message','data':{'content':prompt}}, {'type':'assistant.turn_start','data':{'turnId':'next'}}, {'type':'assistant.message','data':{'content':answer}}, {'type':'assistant.turn_end','data':{'turnId':'next'}}]
        # Write the updated transcript and remember the second prompt as the latest submission.
        self.write()
        auto_cache.remember_submission(self.cfg,self.payload,prompt)
        # Private capture succeeds for the latest completed turn.
        self.assertTrue(auto_cache.capture(self.cfg,self.payload))
        # Looking up the second prompt finds the second answer.
        self.assertEqual(auto_cache.find(self.cfg,self.payload,prompt),(answer,None))
        # Multi-turn conversations are never treated as standalone turns for team sharing.
        self.assertIsNone(auto_cache.read_turn(self.payload))  # not standalone for team sharing
    # Verify that multiple assistant.message chunks inside one turn are joined with blank lines for private cache.
    def test_multiple_text_messages_in_latest_private_turn(self):
        # Insert a second assistant.message block before assistant.turn_end.
        self.entries.insert(4, {'type':'assistant.message','data':{'content':'Here is another detail.','toolRequests':[]}})
        # Persist the modified transcript to disk.
        self.write()
        # Capture should succeed and merge both assistant messages into a single cached answer.
        self.assertTrue(self.capture())
        # Verify the combined answer text matches both chunks separated by '\n\n'.
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.payload['prompt'])[0], 'Binary search halves a sorted search range.\n\nHere is another detail.')
        # Multi-message turns are excluded from standalone team sharing.
        self.assertIsNone(auto_cache.read_turn(self.payload))
    # Verify that reading the latest turn scales via tail-reading even when earlier transcript history exceeds the byte cap.
    def test_long_history_not_a_matching_restriction(self):
        # Old turns may collectively exceed the per-turn resource budget.
        # Add 20 bulky session.info records that exceed the 1000-byte turn budget.
        self.entries += [{'type':'session.info','data':{'detail':'x'*200}} for _ in range(20)]
        # Append a short final turn at the end of the file.
        self.entries += [{'type':'user.message','data':{'content':'Hi'}},{'type':'assistant.message','data':{'content':'Hello!'}},{'type':'assistant.turn_end','data':{}}]
        # Write the large transcript file.
        self.write()
        # Even with a tight 1000-byte per-turn limit, latest=True must still parse the final ('Hi', 'Hello!') turn.
        with patch.dict(os.environ,{'AI_RECEIPT_TRANSCRIPT_TURN_BYTES':'1000'}):
            self.assertEqual(auto_cache.read_turn(self.payload,latest=True),('Hi','Hello!'))
    # Verify that opting out via private_reuse_enabled=False prevents both submission tracking and capture.
    def test_private_opt_out(self):
        # Create a config where private reuse is explicitly disabled.
        cfg=self.cfg|{'private_reuse_enabled':False}
        # Both remember_submission() and capture() must immediately return False.
        self.assertFalse(auto_cache.remember_submission(cfg,self.payload,self.payload['prompt']))
        self.assertFalse(auto_cache.capture(cfg,self.payload))
    # Verify that mismatched or non-existent transcript paths are safely rejected.
    def test_wrong_path_rejected(self):
        # Passing a bogus transcript_path outside Copilot's transcript store must fail capture.
        self.assertFalse(self.capture(payload=self.payload|{'transcript_path':str(self.root/'other.jsonl')}))
    # Verify that general programming topic prompts like "explain python" are eligible for caching.
    def test_python_topic(self):
        # Replace the prompt in the fixture and write it to disk.
        self.entries[1]['data']['content']='explain python'
        self.write()
        # Capture and lookup should both succeed.
        self.assertTrue(self.capture())
        self.assertIsNotNone(auto_cache.find(self.cfg,self.payload,'explain python')[0])
    # Verify that arbitrary non-coding subjects work and that answers are genuinely encrypted inside the SQLite file.
    def test_arbitrary_subject_and_encryption(self):
        # Use a science prompt/answer pair to prove caching isn't hard-coded to software topics.
        self.entries[1]['data']['content']='Compare types of telescopes and their optical designs'
        self.entries[3]['data']['content']='An optical design can use lenses or mirrors.'
        # Write the fixture and capture it into the encrypted SQLite database.
        self.write()
        self.assertTrue(self.capture())
        # Decrypted lookup returns the exact saved answer.
        self.assertEqual(auto_cache.find(self.cfg,self.payload,self.entries[1]['data']['content'])[0],self.entries[3]['data']['content'])
        # Read the raw SQLite file bytes on disk to verify no plaintext prompt or answer text is exposed.
        raw=(self.root/'cache'/'answers-encrypted.sqlite3').read_bytes()
        self.assertNotIn(b'telescopes',raw)
        self.assertNotIn(b'optical design can use',raw)
        # Verify cache_policy_v2=False disables lookup even when an encrypted entry exists.
        self.assertEqual(auto_cache.find(self.cfg|{'cache_policy_v2':False},self.payload,self.entries[1]['data']['content']),(None,None))
        # Verify local_cache refuses to store entries when platform encryption support is unavailable.
        with patch.object(local_cache,'cache_supported',return_value=False):
            self.assertFalse(local_cache.remember('test','m','answer','scope'))
    # Verify the complete hook lifecycle: prompt -> stop capture -> repeat prompt popup -> block/reject without leaking answer to API.
    def test_hook_end_to_end(self):
        # Record all outbound API payloads to prove the plaintext answer is never sent to the server.
        sent=[]
        # Mock HTTP request handler for /api/me, /api/analyse, /api/tool, and /api/decision.
        def req(path,data=None,config=None,timeout=5):
            # Log every outbound request path and payload.
            sent.append((path,data))
            # Return the authenticated user object for /api/me checks.
            if path=='/api/me':
                return self.cfg['user']
            # Assert the hook signaled cache_hit=True to /api/analyse, and return both repetition and cache findings.
            if path=='/api/analyse':
                self.assertTrue(data['cache_hit'])
                return {'findings':[{'id':'r','kind':'exact_repetition'},{'id':'c','kind':'exact_response_cache'}]}
            # Return empty findings for /api/tool or update confirmation for /api/decision.
            return {'findings':[]} if path=='/api/tool' else {'updated':1}
        # Simulate stop capture followed by repeating the prompt and accepting the cached answer in the popup.
        with patch.object(hook,'request',side_effect=req), patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'exact_response_cache'}) as pop:
            # Record submission, run stop hook to capture the transcript, then run prompt hook on the repeat.
            auto_cache.remember_submission(self.cfg,self.payload,self.payload['prompt'])
            hook.main('stop',self.payload,self.cfg)
            out=hook.main('prompt',self.payload,self.cfg)
            # Accepting the cached answer sets continue=False, passes the exact answer to popup, and never leaks it in API calls.
            self.assertIs(out['continue'],False)
            self.assertEqual(pop.call_args.args[0][0]['kind'],'exact_response_cache')
            self.assertIn('Binary search halves',pop.call_args.args[3])
            self.assertNotIn('Binary search halves',json.dumps(sent))
        # Simulate the user clicking Reject in the popup; the hook returns {} so Copilot proceeds normally.
        with patch.object(hook,'request',side_effect=req), patch.object(hook,'popup',return_value={'status':'rejected','kind':'exact_response_cache'}):
            self.assertEqual(hook.main('prompt',self.payload,self.cfg),{})
    # Verify that if the signed-in user changes between prompt submission and stop capture, capture aborts safely.
    def test_switch_between_prompt_and_stop_does_not_store(self):
        # Record submission while logged in as member-a.
        auto_cache.remember_submission(self.cfg,self.payload,self.payload['prompt'])
        # Simulate switching the active device config to member-b before stop fires.
        newer=self.cfg|{'token':'other','user':{'id':'member-b','org_id':'org-b'}}
        # Capture must refuse to store member-a's response under member-b's account.
        with patch.object(client,'load',return_value=newer):
            self.assertFalse(auto_cache.capture(newer,self.payload))
    # Verify that an unpaired device (missing bearer token) never writes anything to the local cache on stop.
    def test_unpaired_stop_does_not_store(self):
        # Passing token=None must cause capture() to return False immediately.
        self.assertFalse(auto_cache.capture(self.cfg|{'token':None},self.payload))
    # Verify that a metadata-only repetition finding (with no local cached answer) never blocks prompt submission.
    def test_metadata_only_repeat_does_not_block(self):
        # When backend returns exact_repetition and user acknowledges it manually, hook returns {} (allow prompt).
        with patch.object(hook,'request',return_value={'findings':[{'id':'r','kind':'exact_repetition'}]}), patch.object(hook,'popup',return_value={'status':'accepted_manual','kind':'exact_repetition'}):
            self.assertEqual(hook.main('prompt',self.payload,self.cfg),{})

# Standard unittest entry point when executed directly.
if __name__=='__main__':
    unittest.main()

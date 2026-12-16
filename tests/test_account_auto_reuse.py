# ==============================================================================
# File: tests/test_account_auto_reuse.py
# What this file does in our project:
#   Integration test suite verifying the full native answer-reuse lifecycle
#   from IDE transcript capture through backend FastAPI routes, SQLite storage,
#   and an in-memory Redis simulator.
# What it is responsible for:
#   1. Testing automatic capture and private/shared reuse in the native hook flow.
#   2. Verifying Redis cache promotion after repeated hits and graceful DB fallback
#      when Redis experiences an outage.
#   3. Enforcing organisation/team isolation, consent checks, device revocation,
#      TTL expiry, and private-only reuse when sharing is disabled.
# ==============================================================================
"""Native hooks + real API/auth/SQL (SQLite), with in-memory Redis simulation.
No paid provider, real Copilot session or PostgreSQL connection is used.
Run as a separate process: python tests/test_account_auto_reuse.py
"""
# Import standard-library modules for JSON fixtures, env vars, sys.path, temp dirs, and unittest.
import json, os, sys, tempfile, unittest
# Import Path for building OS-independent paths to repo folders and transcript fixtures.
from pathlib import Path
# Import patch to isolate module globals (DB engine, Redis client, HOME, popup UI) during tests.
from unittest.mock import patch

# Resolve the project root directory (parent of tests/).
ROOT=Path(__file__).resolve().parents[1]
# Prepend integration/ and backend/ to sys.path so both companion and server modules can be imported.
sys.path[:0]=[str(ROOT/'integration'),str(ROOT/'backend')]
# Import FastAPI so we can mount our execution/reuse router onto a test app instance.
from fastapi import FastAPI
# Import TestClient to call FastAPI endpoints synchronously in-process without a live TCP port.
from fastapi.testclient import TestClient
# Import SQLAlchemy helpers to seed test orgs/users/sessions and mutate/inspect database tables directly.
from sqlalchemy import insert, update, delete, select, create_engine
# Import backend modules (store, function, execution) and integration modules (auto_cache, shared_cache, hook, client).
import store, function, execution, auto_cache, shared_cache, hook, client
# Import digest() to hash device bearer tokens the exact same way production authentication does.
from security import digest

# Lightweight in-memory mock of a Redis client so we can test cache promotion and Redis failures without a Redis server.
class FakeRedis:
    # Initialize an empty key-value store, a call audit log, and an outage toggle flag.
    def __init__(self):
        # Dictionary simulating Redis key-value storage.
        self.values={}
        # List recording ('get'/'setex', key) operations for test inspection.
        self.calls=[]
        # When True, every Redis command raises ConnectionError to simulate an outage.
        self.fail=False
    # Simulate Redis GET: log the lookup, fail if outage mode is active, or return cached value.
    def get(self,k):
        # Record the read attempt in the audit log.
        self.calls.append(('get',k))
        # Simulate a Redis connection failure when testing DB fallback behaviour.
        if self.fail:
            raise ConnectionError('simulated redis outage')
        # Return the stored value or None on cache miss.
        return self.values.get(k)
    # Simulate Redis SET with optional NX (set-if-not-exists) semantics.
    def set(self,k,v,nx=False,ex=None):
        # Simulate a Redis outage if fail is enabled.
        if self.fail:
            raise ConnectionError('simulated redis outage')
        # Respect Redis NX semantics by refusing to overwrite an existing key.
        if nx and k in self.values:
            return False
        # Store the key-value pair and report success.
        self.values[k]=v
        return True
    # Simulate Redis SETEX (set key with expiration TTL).
    def setex(self,k,ttl,v):
        # Simulate a Redis outage if fail is enabled.
        if self.fail:
            raise ConnectionError('simulated redis outage')
        # Save the value in memory, log the write, and return True.
        self.values[k]=v
        self.calls.append(('setex',k))
        return True
    # Simulate Redis DELETE for one or more keys (used during cache invalidation).
    def delete(self,*keys):
        # Simulate a Redis outage if fail is enabled.
        if self.fail:
            raise ConnectionError('simulated redis outage')
        # Remove each specified key if present without raising on missing keys.
        for key in keys:
            self.values.pop(key,None)

# Test case covering the end-to-end native hook + backend reuse and isolation workflows.
class Flow(unittest.TestCase):
    # Provision a fresh SQLite DB, FastAPI TestClient, FakeRedis, four test users, and temp directories before every test.
    def setUp(self):
        # Test-owned database, never the actual project's configured database.
        # Create a temporary directory for the test SQLite file and managed key, scheduled for cleanup.
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # Convert temp directory name into a Path object.
        test_path=Path(temp.name)
        # Create an isolated SQLite engine allowing cross-thread access for FastAPI TestClient.
        self.engine=create_engine('sqlite:///'+(test_path/'test.db').as_posix(),connect_args={'check_same_thread':False})
        # Ensure the SQLAlchemy connection pool is disposed when the test finishes.
        self.addCleanup(self.engine.dispose)
        # Patch the global database engine across store, function, and execution modules to point at our test SQLite DB.
        for module in (store,function,execution):
            e=patch.object(module,'engine',self.engine)
            e.start()
            self.addCleanup(e.stop)
        # Configure a test-local prompt match key file and disable managed key lookup in env vars.
        env=patch.dict(os.environ,{'PROMPT_MATCH_KEY_FILE':str(test_path/'match.key'),'PROMPT_MATCH_MANAGED_KEY':'0'})
        env.start()
        self.addCleanup(env.stop)
        # Create all database tables defined in store.metadata inside the temporary SQLite DB.
        store.metadata.create_all(self.engine)
        # Instantiate our fake Redis client and patch it into the function module.
        self.redis=FakeRedis()
        r=patch.object(function,'redis_client',self.redis)
        r.start()
        self.addCleanup(r.stop)
        # Build a clean FastAPI app and register the execution/cache API routes on it.
        self.api=FastAPI()
        execution.install(self.api)
        # Wrap the FastAPI app in a TestClient and register cleanup.
        self.http=TestClient(self.api)
        self.addCleanup(self.http.close)
        # Keep references to seeded user dicts by ID for reuse in test assertions.
        self.users={}
        # Seed two organisations ('one', 'two') and four users across teams/orgs in a transaction.
        with store.engine.begin() as c:
            # Enable cross-user repetition sharing on both test organisations initially.
            for org in ('one','two'):
                c.execute(insert(store.orgs).values(id=org,name=org,config={'cross_user_repetition':True}))
            # Create users a & b (org 'one', team 'dev'), c (org 'one', team 'other'), and d (org 'two', team 'dev').
            for id,org,team in [('a','one','dev'),('b','one','dev'),('c','one','other'),('d','two','dev')]:
                user=dict(id=id,org_id=org,email=f'{id}@example.test',name=id,department='engineering',team=team,role='member',active=True,password='test',extra_roles=[])
                # Insert the user row and cache the dict locally.
                c.execute(insert(store.users).values(**user))
                self.users[id]=user
                # Insert an active device session token ('token-<a>') valid for 600 seconds.
                c.execute(insert(store.sessions).values(token_hash=digest('token-'+id),user_id=id,kind='device',label='test',created=store.ts(),expires=store.ts()+600))
        # Default companion configuration for user 'a' with cache, auto_cache, matching consent, and auto_share enabled.
        self.cfg=dict(url='http://localhost:8000',token='token-a',user=self.users['a'],legacy=True,cache_enabled=True,auto_cache=True,cache_policy_v2=True,matching_consent=True,auto_share_answers=True)
        # Sample prompt and synthetic answer used across capture/publish/reuse assertions.
        self.prompt='Explain binary search in Python.'
        self.answer='Binary search halves a sorted range.'
        # Simulated VS Code hook payload for prompt submission.
        self.event={'sessionId':'test-session','prompt':self.prompt,'cwd':str(ROOT)}
        # Build the privacy-preserving shared_cache payload (hashes/fingerprints, no raw prompt).
        self.data=shared_cache.payload(self.prompt,shared_cache.NATIVE_CONTEXT)
        # Create another temp directory to isolate device-local files and mock APPDATA transcripts.
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir=Path(d.name)
        # Redirect auto_cache.HOME to the temporary directory so no real user home files are written.
        p=patch.object(auto_cache,'HOME',self.dir/'device')
        p.start()
        self.addCleanup(p.stop)
    # Stubbed HTTP request helper used by hook/client/shared_cache: stubs /api/analyse, /api/tool, /api/decision, and forwards reuse calls to TestClient.
    def request(self,path,data=None,config=None,timeout=5,method=None):
        # Pretend the analysis backend flagged an exact_repetition finding.
        if path=='/api/analyse':
            return {'findings':[{'kind':'exact_repetition'}]}
        # Return empty findings for pre-tool checks.
        if path=='/api/tool':
            return {'findings':[]}
        # Acknowledge decision logging calls without hitting an external server.
        if path=='/api/decision':
            return {}
        # Forward all other calls (e.g., /api/hooks/...) directly to our real FastAPI TestClient.
        r=self.http.request(method or 'POST',path,json=data,headers={'Authorization':'Bearer '+config['token']})
        # Raise an exception on 4xx/5xx responses to match client.request() behaviour.
        r.raise_for_status()
        # Return parsed JSON response body.
        return r.json()
    # Convenience helper to POST to a backend route as a specific user ('a' by default) using self.data or custom JSON.
    def post(self,path,who='a',data=None):
        return self.http.post(path,json=self.data if data is None else data,headers={'Authorization':'Bearer token-'+who})
    # Convenience helper to publish self.answer for self.prompt via the shared hooks publish endpoint.
    def publish(self):
        return self.post('/api/hooks/publish',data=self.data|{'answer':self.answer,'lifetime_hours':168})
    # Verify that a completed VS Code Copilot transcript is captured silently on stop and reused via popup on the next prompt.
    def test_capture_publish_and_reuse_native_hook(self):
        # Known JSONL format from VS Code's transcript service. No synthetic answer
        # is generated by AI Receipt; the fixture represents the provider response.
        # Build the expected Copilot Chat transcript path inside our mock APPDATA folder.
        path=self.dir/'Code'/'User'/'GitHub.copilot-chat'/'transcripts'/'test-session.jsonl'
        path.parent.mkdir(parents=True)
        # Construct realistic JSONL transcript events representing one completed user/assistant turn.
        rows=[{'type':'session.start','data':{'version':1,'sessionId':'test-session'}},{'type':'user.message','data':{'content':self.prompt,'attachments':[]}},{'type':'assistant.turn_start','data':{'turnId':'x'}},{'type':'assistant.message','data':{'content':self.answer,'toolRequests':[]}},{'type':'assistant.turn_end','data':{'turnId':'x'}}]
        # Write the transcript lines to disk as UTF-8 JSONL.
        path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
        # Simulate the stop-hook payload referencing the transcript file and end_turn reason.
        stop=self.event|{'transcriptPath':str(path),'stopReason':'end_turn'}
        # Patch APPDATA, config loaders, request dispatchers, and proposal helpers so no per-answer approval popup runs.
        with patch.dict(os.environ,{'APPDATA':str(self.dir)}),patch.object(shared_cache,'load',return_value=self.cfg),patch.object(client,'load',return_value=self.cfg),patch.object(shared_cache,'request',side_effect=self.request),patch.object(hook,'request',side_effect=self.request),patch.object(hook,'caveman_proposal',return_value=(None,[])),patch.object(hook,'repository_proposal',return_value=None),patch.object(shared_cache,'review_publication',side_effect=AssertionError('Per-answer approval must not run')):
            # During initial prompt submission and stop-time capture, no popup should be shown to the user.
            with patch.object(hook,'popup') as pop:
                # First prompt has no cached answer yet, so hook returns empty dict and does not open a popup.
                self.assertEqual(hook.main('prompt',self.event,self.cfg),{})
                pop.assert_not_called()
                # Capturing on stop saves/publishes the turn silently without interrupting the user.
                self.assertTrue(auto_cache.capture(self.cfg,stop))
                pop.assert_not_called()
            # Simulate submitting the exact same prompt again in a second chat session.
            repeated=self.event|{'sessionId':'second-session'}
            # Mock popup callback verifying the cached answer, finding kind, and server-side validate_reuse() check.
            def accept(items,original,proposal,answer,**kwargs):
                self.assertEqual(answer,self.answer)
                self.assertEqual(items[0]['kind'],'exact_response_cache')
                self.assertTrue(kwargs['validate_reuse']())
                return {'status':'accepted_block_requested','kind':'exact_response_cache'}
            # When the user accepts the cached answer in the popup, the hook blocks the redundant LLM call.
            with patch.object(hook,'popup',side_effect=accept):
                out=hook.main('prompt',repeated,self.cfg)
                self.assertIs(out['continue'],False)
            # When the user rejects the cached answer, the hook returns {} so the prompt proceeds normally.
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'exact_response_cache'}):
                self.assertEqual(hook.main('prompt',repeated,self.cfg),{})
        # Verify the answer was persisted in the backend SQL database under the private-native-answer context.
        with store.engine.connect() as c:
            self.assertEqual(c.execute(select(store.answers.c.answer).where(store.answers.c.context=="private-native-answer")).scalar_one(),self.answer)
    # Verify that repeated hits promote the answer into Redis and that DB fallback works if Redis goes down.
    def test_redis_promotion_and_fallback(self):
        # Publish the answer first so it exists in SQLite.
        self.assertEqual(self.publish().status_code,200)
        # Request reuse twice to cross the promotion threshold into the Redis hot cache.
        for _ in range(2):
            self.assertEqual(self.post('/api/hooks/reuse').json()['answer'],self.answer)
        # Confirm an approved-current Redis key was populated.
        self.assertTrue(any(k.startswith('ar:approved-current:') for k in self.redis.values))
        # Verify teammate 'b' (same org and team) receives the promoted cached answer.
        self.assertEqual(self.post('/api/hooks/reuse','b').json()['answer'],self.answer)
        # Simulate a sudden Redis outage.
        self.redis.fail=True
        # Confirm reuse still succeeds by falling back seamlessly to SQLite.
        self.assertEqual(self.post('/api/hooks/reuse','b').json()['answer'],self.answer)
    # Verify that shared answers are visible only to teammates in the same org and team.
    def test_organisation_and_team_isolation(self):
        # Publish as user 'a' (org 'one', team 'dev').
        self.assertEqual(self.publish().status_code,200)
        # Teammate 'b' (org 'one', team 'dev') should get a cache hit.
        self.assertTrue(self.post('/api/hooks/reuse','b').json()['hit'])
        # User 'c' (different team) and user 'd' (different org) must not see user 'a's shared answer.
        for who in ('c','d'):
            self.assertEqual(self.post('/api/hooks/reuse',who).json(),{'hit':False})
    # Verify that publishing is rejected when user consent is False or when the org disables cross-user sharing.
    def test_no_consent_and_disabled_org(self):
        # Missing/false user consent should trigger HTTP 422 validation failure.
        self.assertEqual(self.post('/api/hooks/publish',data=self.data|{'consent':False,'answer':self.answer,'lifetime_hours':168}).status_code,422)
        # Disable cross_user_repetition at the organisation level.
        with store.engine.begin() as c:
            c.execute(update(store.orgs).where(store.orgs.c.id=='one').values(config={'cross_user_repetition':False}))
        # Publishing to the shared team cache must now be forbidden with HTTP 403.
        self.assertEqual(self.publish().status_code,403)
    # Verify that deleting an answer from the authoritative DB immediately prevents reuse even if Redis still holds it.
    def test_revoke_after_cache_hit(self):
        # Publish and hit twice so the answer is promoted into Redis.
        self.assertEqual(self.publish().status_code,200)
        self.post('/api/hooks/reuse')
        self.post('/api/hooks/reuse')
        # A stale Redis value must not bypass the authoritative DB check.
        # Delete the answer row directly from SQLite to simulate revocation/deletion.
        with store.engine.begin() as c:
            c.execute(delete(store.answers))
        # Accepting the reuse must re-validate against SQLite and report a miss.
        self.assertEqual(self.post('/api/hooks/reuse/accept').json(),{'hit':False})
    # Verify that revoked device sessions return 401 and expired answers are never served.
    def test_expired_or_revoked_device(self):
        # Publish a valid answer as user 'a'.
        self.assertEqual(self.publish().status_code,200)
        # Revoke user 'b's device session from the sessions table.
        with store.engine.begin() as c:
            c.execute(delete(store.sessions).where(store.sessions.c.user_id=='b'))
        # User 'b' must now receive HTTP 401 Unauthorized when trying to reuse.
        self.assertEqual(self.post('/api/hooks/reuse','b').status_code,401)
        # Force the published answer's expiry timestamp into the past.
        with store.engine.begin() as c:
            c.execute(update(store.answers).values(expires=store.ts()-1))
        # Expired answers must no longer hit even for the original author.
        self.assertEqual(self.post('/api/hooks/reuse').json(),{'hit':False})

    # Verify that private per-user reuse still works when all team sharing and cache opt-in flags are disabled.
    def test_private_without_any_sharing_permission(self):
        # Disable sharing, matching consent, and auto_cache flags in local config.
        cfg=self.cfg|{'matching_consent':False,'auto_share_answers':False,'cache_enabled':False,'auto_cache':False,'cache_policy_v2':False}
        # Also disable cross_user_repetition on the organisation.
        with store.engine.begin() as c:
            c.execute(update(store.orgs).where(store.orgs.c.id=='one').values(config={'cross_user_repetition':False}))
        # Use a short greeting prompt/answer pair that shouldn't require team sharing.
        prompt='Hi'
        answer='Hello! How can I help you today?'
        # Build the prompt event dict for this private prompt.
        event=self.event|{'prompt':prompt}
        # Prepare a Copilot transcript file containing the Hi / Hello conversation turn.
        path=self.dir/'Code'/'User'/'GitHub.copilot-chat'/'transcripts'/'test-session.jsonl'
        path.parent.mkdir(parents=True)
        rows=[{'type':'session.start','data':{'version':1,'sessionId':'test-session'}},{'type':'user.message','data':{'content':prompt}},{'type':'assistant.turn_start','data':{'turnId':'x'}},{'type':'assistant.message','data':{'content':answer}},{'type':'assistant.turn_end','data':{'turnId':'x'}}]
        path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
        # Patch environment/loaders/network and assert team sharing review_publication is never invoked.
        with patch.dict(os.environ,{'APPDATA':str(self.dir)}),patch.object(shared_cache,'load',return_value=cfg),patch.object(client,'load',return_value=cfg),patch.object(shared_cache,'request',side_effect=self.request),patch.object(hook,'request',side_effect=self.request),patch.object(hook,'caveman_proposal',return_value=(None,[])),patch.object(hook,'repository_proposal',return_value=None),patch.object(shared_cache,'review_publication',side_effect=AssertionError('Unexpected sharing approval')):
            # Verify initial prompt passes through and stop capture stores the private answer silently.
            with patch.object(hook,'popup') as pop:
                self.assertEqual(hook.main('prompt',event,cfg),{})
                pop.assert_not_called()
                self.assertTrue(auto_cache.capture(cfg,event|{'transcriptPath':str(path),'stopReason':'end_turn'}))
            # Create a second session event repeating the same prompt.
            repeat=event|{'sessionId':'second-session'}
            # Verify accepting the popup blocks the prompt in both legacy and non-legacy modes and passes the saved answer.
            with patch.object(hook,'popup',return_value={'status':'accepted_block_requested','kind':'exact_response_cache'}) as pop:
                out=hook.main('prompt',event,cfg)
                self.assertIs(out['continue'],False)
                out=hook.main('prompt',repeat,cfg)
                self.assertIs(out['continue'],False)
                self.assertEqual(out['decision'],'block')
                self.assertEqual(pop.call_args.args[3],answer)
                self.assertEqual(hook.main('prompt',repeat,cfg|{'legacy':False})['decision'],'block')
            # Verify rejecting the popup in reuse_prompt or transform mode lets the prompt continue unmodified.
            with patch.object(hook,'popup',return_value={'status':'rejected','kind':'exact_response_cache'}):
                self.assertEqual(hook.main('reuse_prompt',repeat,cfg),{})
                self.assertEqual(hook.main('transform',repeat|{'transformedPrompt':prompt},cfg),{})
        # Compute the private fingerprint for the prompt to test the private reuse endpoint directly.
        data={'fingerprint':shared_cache.fingerprint(prompt)}
        # Author 'a' gets the private cached answer back.
        self.assertEqual(self.post('/api/hooks/private/reuse',data=data).json()['answer'],answer)
        # Teammate 'b' and external user 'd' must NOT see author 'a's private answer.
        self.assertEqual(self.post('/api/hooks/private/reuse','b',data).json(),{'hit':False})
        self.assertEqual(self.post('/api/hooks/private/reuse','d',data).json(),{'hit':False})
        # A slightly different prompt ('Hi!') has a different fingerprint and must miss.
        self.assertEqual(self.post('/api/hooks/private/reuse',data={'fingerprint':shared_cache.fingerprint(prompt+'!')}).json(),{'hit':False})
        # Confirm the private answer was also promoted into Redis after hits.
        self.assertTrue(any(k.startswith('ar:approved-current:') for k in self.redis.values))
        # Simulate Redis failure and verify private reuse still succeeds via SQLite fallback.
        self.redis.fail=True
        self.assertEqual(self.post('/api/hooks/private/reuse',data=data).json()['answer'],answer)
        # Confirm only 'private-native-answer' rows were stored in SQLite (no shared team publication).
        with store.engine.connect() as c:
            self.assertEqual(c.execute(select(store.answers.c.context)).scalars().all(),['private-native-answer'])

    # Verify that deleting a private answer from SQLite invalidates/bypasses stale Redis cache entries.
    def test_private_revoke_invalidates_redis(self):
        # Compute the private prompt fingerprint.
        data={'fingerprint':shared_cache.fingerprint(self.prompt)}
        # Publish directly to the private endpoint.
        self.assertEqual(self.post('/api/hooks/private/publish',data=data|{'answer':self.answer}).status_code,200)
        # Trigger two reuse hits so the entry is cached in Redis.
        for _ in range(2):
            self.assertEqual(self.post('/api/hooks/private/reuse',data=data).json()['answer'],self.answer)
        # Delete the underlying database row to revoke the private answer.
        with store.engine.begin() as c:
            c.execute(delete(store.answers))
        # Accepting the private reuse must detect the deletion in SQLite and report hit=False.
        self.assertEqual(self.post('/api/hooks/private/reuse/accept',data=data).json(),{'hit':False})

# Standard unittest entry point when executed directly as a standalone test script.
if __name__=='__main__':
    unittest.main()

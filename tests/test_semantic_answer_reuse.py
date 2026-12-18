# ==============================================================================
# File: tests/test_semantic_answer_reuse.py
# Purpose: Integration tests for semantic answer caching, lookup, capture,
#          team/private isolation, revalidation, and pgvector query binding.
# Responsibilities:
#   - Reuse the isolated database/device/Redis test fixture from
#     test_account_auto_reuse without running that suite's test methods.
#   - Replace the embedding encoder with deterministic orthogonal/near vectors
#     so semantic similarity tests run fast without ML weights or LLM calls.
#   - Verify exact-cache precedence, Copilot transcript capture -> semantic hit,
#     rejection preservation, private/team/org isolation, cache revalidation,
#     similarity threshold & consent gates, and PostgreSQL vector SQL binding.
# ==============================================================================
"""API/auth/SQLite integration with simulated encoder vectors, no provider calls."""
# Standard library modules for env vars, sys.modules mocking, JSONL transcripts, and unittest.
import os, sys, json, unittest
# Path builds cross-platform transcript paths inside the temporary test directory.
from pathlib import Path
# patch replaces encoder methods, environment variables, and client/hook functions.
from unittest.mock import patch
# SQLAlchemy helpers for querying vector rows and updating org settings directly.
from sqlalchemy import delete, update, select
# Base integration test module providing the isolated DB/device/Redis fixture.
import test_account_auto_reuse as base
# Backend and integration modules involved in caching, hook handling, and semantic lookup.
import store, function, execution, shared_cache, semantic_cache, hook, auto_cache, client, semantic_reuse
# Router subpackage holding the semantic_encoder instance that we stub out in prepare().
from model_router import semantic_encoder

# Test suite covering semantic answer reuse flows end-to-end against SQLite + TestClient.
class SemanticFlow(unittest.TestCase):
    # Reuse the isolated database/device/Redis fixture, not the other test methods.
    setUp = base.Flow.setUp
    # Reuse the base fixture's HTTP helper for authenticated backend requests.
    request = base.Flow.request
    # Reuse the base fixture's POST helper for hitting semantic hook endpoints.
    post = base.Flow.post

    # Configure deterministic encoder vectors, rank-only mode, and local request/config patches.
    def prepare(self):
        # Disable legacy mode on the active test config so modern semantic reuse paths run.
        self.cfg = self.cfg | {'legacy':False}
        # Pin the encoder revision string to a deterministic fixture ID and auto-clean on teardown.
        p=patch.object(semantic_encoder,'revision','fixture-encoder');p.start();self.addCleanup(p.stop)
        # Distinct mathematical vectors, not a claimed real encoder evaluation.
        def encode(s):
            # Start with a 384-dimensional zero vector matching the schema's embedding width.
            v=[0.0]*384
            # Map the original prompt to unit vector along axis 0.
            if s==self.prompt:v[0]=1
            # Map the test paraphrase close to axis 0 (cosine ~0.98) so it matches the prompt.
            elif s==self.paraphrase:v[0]=.98;v[1]=.2
            # Map any unrelated string to orthogonal axis 2 (cosine 0.0) so it never matches.
            else:v[2]=1
            # Return the synthetic 384-d embedding vector.
            return v
        # Define a paraphrased version of self.prompt used to trigger semantic (non-exact) matches.
        self.paraphrase='How does binary search work in Python?'
        # Patch semantic_encoder.encode to use our synthetic vector mapping for this test.
        p=patch.object(semantic_encoder,'encode',side_effect=encode);p.start();self.addCleanup(p.stop)
        # Clear any external threshold and enable semantic rank-only mode by default.
        p=patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'','MATCH_SEMANTIC_RANK_ONLY':'1'});p.start();self.addCleanup(p.stop)
        # Patch load() across cache and client modules so they read self.cfg instead of disk.
        for mod in (shared_cache,semantic_cache,client):
            # Start the load() patch and register cleanup with unittest.
            p=patch.object(mod,'load',return_value=self.cfg);p.start();self.addCleanup(p.stop)
        # Patch request() across cache and hook modules to route HTTP calls through TestClient.
        for mod in (shared_cache,semantic_cache,hook):
            # Start the request() patch and register cleanup with unittest.
            p=patch.object(mod,'request',side_effect=self.request);p.start();self.addCleanup(p.stop)

    # Helper to construct a semantic reuse API request payload with scope/consent flags.
    def query(self,prompt=None,private=True,shared=False,consent=True):
        # Default to self.paraphrase when no custom prompt string is supplied.
        return dict(prompt=prompt or self.paraphrase,private=private,shared=shared,consent=consent)

    # Helper to publish an exact answer (private and optionally team-shared) and index its vector.
    def publish_index(self,shared=False):
        # Publish the prompt/answer pair to the user's private exact cache.
        self.assertTrue(shared_cache.private_publish(self.prompt,self.answer,self.cfg,self.event))
        # When shared=True, also publish the same answer to the team's native shared cache.
        if shared:self.assertTrue(shared_cache.native_publish(self.prompt,self.answer,self.cfg,self.event))
        # Index the prompt's semantic vector; expect 2 indexed entries (private+shared) or 1 (private).
        self.assertEqual(semantic_cache.index(self.prompt,self.cfg,self.event,True,shared),2 if shared else 1)

    # Verify exact cache hits take priority and never invoke semantic lookup.
    def test_exact_path_unchanged_and_semantic_never_called(self):
        # Initialize encoder patches and publish/index the baseline prompt and answer.
        self.prepare();self.publish_index()
        # Mock popup callback verifying the exact cache hit metadata and accepting reuse.
        def accept(items, original, proposal, answer, **kw):
            # Confirm the popup was offered an exact_response_cache hit with the expected answer.
            self.assertEqual(items[0]['kind'],'exact_response_cache');self.assertEqual(answer,self.answer)
            # Confirm live revalidation succeeds and return an accept-and-block status.
            self.assertTrue(kw['validate_reuse']());return {'status':'accepted_block_requested'}
        # Fail the test if semantic_cache.lookup is called during an exact prompt match.
        with patch.object(semantic_cache,'lookup',side_effect=AssertionError('Exact hit must bypass semantic lookup')),patch.object(hook,'popup',side_effect=accept):
            # Running the reuse_prompt hook with the exact prompt must short-circuit (continue=False).
            self.assertFalse(hook.main('reuse_prompt',self.event,self.cfg)['continue'])

    # Verify capturing a Copilot transcript with attachments indexes a vector that later hits semantically.
    def test_native_capture_attachment_then_semantic_accept(self):
        # Set up deterministic encoder vectors and client/hook patches.
        self.prepare()
        # Build the expected Copilot Chat transcript path inside our temp APPDATA directory.
        path=self.dir/'Code'/'User'/'GitHub.copilot-chat'/'transcripts'/'test-session.jsonl';path.parent.mkdir(parents=True)
        # Construct a realistic 5-event JSONL session transcript including a user context attachment.
        rows=[{'type':'session.start','data':{'version':1,'sessionId':'test-session'}},{'type':'user.message','data':{'content':self.prompt,'attachments':[{'type':'context'}]}},{'type':'assistant.turn_start','data':{'turnId':'x'}},{'type':'assistant.message','data':{'content':self.answer,'toolRequests':[]}},{'type':'assistant.turn_end','data':{'turnId':'x'}}]
        # Write the JSONL events to disk so auto_cache.capture can parse the transcript.
        path.write_text('\n'.join(map(json.dumps,rows)),encoding='utf-8')
        # Build the stop-hook event payload pointing at the transcript file.
        stop=self.event|{'transcriptPath':str(path),'stopReason':'end_turn'}
        # Point APPDATA to our temp directory so auto_cache locates the transcript.
        with patch.dict(os.environ,{'APPDATA':str(self.dir)}):
            # Spy on hook.popup to ensure initial prompt/capture steps do not pop up unexpectedly.
            with patch.object(hook,'popup') as pop:
                # Before capture, reuse_prompt finds nothing and does not show a popup.
                self.assertEqual(hook.main('reuse_prompt',self.event,self.cfg),{});pop.assert_not_called()
                # Capturing the completed turn succeeds and indexes the answer without a popup.
                self.assertTrue(auto_cache.capture(self.cfg,stop));pop.assert_not_called()
        # Query the database directly to verify 1 vector row was stored in answer_vectors.
        with store.engine.connect() as c:
            # Confirm exactly one indexed answer vector exists after capture.
            self.assertEqual(c.execute(select(store.answer_vectors.c.answer_id)).all().__len__(),1)
        # Same chat and different chat both reuse the account-scoped vector.
        for sid in ('test-session','another-session'):
            # Construct a new prompt event using the paraphrase across each session ID.
            event=self.event|{'sessionId':sid,'prompt':self.paraphrase}
            # Mock popup callback confirming a semantic_response_cache hit and accepting it.
            def accept(items, original, proposal, answer, **kw):
                # Verify the UI item kind is semantic_response_cache and the captured answer matches.
                self.assertEqual(items[0]['kind'],'semantic_response_cache');self.assertEqual(answer,self.answer)
                # Confirm reuse revalidation passes and tell the hook to block the duplicate LLM call.
                self.assertTrue(kw['validate_reuse']());return {'status':'accepted_block_requested'}
            # Run the reuse_prompt hook and verify it blocks further execution with the cached answer.
            with patch.object(hook,'popup',side_effect=accept):
                # Trigger reuse_prompt and assert continue=False and decision='block'.
                result=hook.main('reuse_prompt',event,self.cfg);self.assertFalse(result['continue']);self.assertEqual(result['decision'],'block')

    # Verify rejecting a semantic reuse suggestion leaves the prompt untouched and skips compression.
    def test_reject_unchanged_and_no_transform(self):
        # Set up encoder and publish/index the prompt and answer.
        self.prepare();self.publish_index()
        # Create an event with the paraphrased prompt.
        event=self.event|{'prompt':self.paraphrase}
        # Simulate the user clicking "reject" in the reuse popup.
        with patch.object(hook,'popup',return_value={'status':'rejected'}):
            # Hook must return empty dict so the original prompt proceeds normally.
            self.assertEqual(hook.main('reuse_prompt',event,self.cfg),{})
        # Ensure caveman_proposal is not invoked on an already-transformed prompt after rejection.
        with patch.object(hook,'caveman_proposal',side_effect=AssertionError('Rejected reuse must preserve prompt')):
            # Verify the transform hook returns empty dict without altering the prompt.
            self.assertEqual(hook.main('transform',event|{'transformedPrompt':self.paraphrase},self.cfg),{})

    # Verify private answers stay private and shared answers respect team and org-setting boundaries.
    def test_private_and_team_isolation(self):
        # Set up encoder and publish both private and team-shared copies for user 'a'.
        self.prepare();self.publish_index(shared=True)
        # Users 'b' (same team), 'c' (different team), and 'd' (different org) cannot see private entries.
        for who in ('b','c','d'):
            # Private lookup by any other user must miss.
            self.assertFalse(self.post('/api/hooks/semantic/reuse',who,self.query()).json()['hit'])
        # Teammate 'b' querying with shared=True receives user 'a's shared answer.
        self.assertEqual(self.post('/api/hooks/semantic/reuse','b',self.query(private=False,shared=True)).json()['answer'],self.answer)
        # Users 'c' (other team) and 'd' (other org) must still miss even with shared=True.
        for who in ('c','d'):
            # Confirm out-of-team and cross-org users get hit=False for shared lookup.
            self.assertFalse(self.post('/api/hooks/semantic/reuse',who,self.query(private=False,shared=True)).json()['hit'])
        # Turn off cross_user_repetition at the organisation level in the database.
        with store.engine.begin() as c:c.execute(update(store.orgs).where(store.orgs.c.id=='one').values(config={'cross_user_repetition':False}))
        # Teammate 'b' must immediately lose access to shared reuse once org repetition is disabled.
        self.assertFalse(self.post('/api/hooks/semantic/reuse','b',self.query(private=False,shared=True)).json()['hit'])

    # Verify confirming a cached semantic candidate fails after the underlying answer is replaced.
    def test_revalidation_after_delete_or_replacement(self):
        # Set up encoder and publish/index the initial prompt and answer.
        self.prepare();self.publish_index()
        # Look up the semantic candidate for the paraphrase.
        candidate=semantic_cache.lookup(self.paraphrase,self.cfg,self.event)
        # Confirm the candidate validates cleanly before any mutation.
        self.assertTrue(semantic_cache.confirm(self.paraphrase,self.cfg,self.event,candidate))
        # Overwrite the private answer for the prompt with a newer answer.
        self.assertTrue(shared_cache.private_publish(self.prompt,'New answer.',self.cfg,self.event))
        # Confirming the stale candidate must now return False because the answer changed.
        self.assertFalse(semantic_cache.confirm(self.paraphrase,self.cfg,self.event,candidate))
        # A fresh reuse request must also miss because the old vector no longer matches the active answer.
        self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])

    # Verify similarity threshold cutoffs, rank-only gating, and server/client consent checks.
    def test_cutoff_config_and_no_fake_default(self):
        # Set up encoder and publish/index the initial prompt and answer.
        self.prepare();self.publish_index()
        # With an explicit threshold of 0.9, paraphrase (~0.98) hits and unrelated (0.0) misses.
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'0.9'}):
            # Paraphrase passes the 0.9 similarity cutoff.
            self.assertTrue(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])
            # Unrelated text scores 0.0 and is rejected by the 0.9 cutoff.
            self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query('Unrelated test input')).json()['hit'])
        # With empty threshold and rank-only disabled, no fake fallback threshold is used (must miss).
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':'','MATCH_SEMANTIC_RANK_ONLY':'0'}):
            # Confirm semantic reuse refuses to match without an active threshold or rank-only flag.
            self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query()).json()['hit'])
        # Requests with consent=False must be rejected server-side.
        self.assertFalse(self.post('/api/hooks/semantic/reuse',data=self.query(consent=False)).json()['hit'])
        # Build a client config where matching_consent is locally False.
        denied=self.cfg|{'matching_consent':False}
        # Confirm local lookup returns None immediately without making any network request.
        with patch.object(semantic_cache,'load',return_value=denied),patch.object(semantic_cache,'request') as request:
            # Local consent denial must short-circuit lookup to None.
            self.assertIsNone(semantic_cache.lookup(self.paraphrase,denied,self.event))
            # Confirm zero HTTP calls were sent when local matching_consent is False.
            request.assert_not_called()

    # Verify PostgreSQL pgvector nearest-neighbor SQL compiles and binds the vector parameter cleanly.
    def test_postgres_query_bind_compiles(self):
        # Import MagicMock, PostgreSQL dialect, and SimpleNamespace locally for this dialect check.
        from unittest.mock import MagicMock
        # Import PostgreSQL dialect so SQLAlchemy compiles pgvector CAST syntax.
        from sqlalchemy.dialects import postgresql
        # SimpleNamespace provides a lightweight options object for semantic_reuse.nearest.
        from types import SimpleNamespace
        # Ensure prepare() initializes fixture attributes cleanly.
        self.prepare()
        # Create a mock DB connection pretending to be PostgreSQL and returning no rows.
        c=MagicMock();c.dialect.name='postgresql';c.execute.return_value.first.return_value=None
        # Invoke nearest() with a 384-d query vector and capture the SQL + bind params sent to execute().
        semantic_reuse.nearest(c,self.users['a'],SimpleNamespace(private=True,shared=False,consent=True),[1.]+[0.]*383,'fixture-encoder')
        # Unpack the SQLAlchemy query object and bind-parameter dict from the mock call.
        query,params=c.execute.call_args.args
        # Compile the query against the PostgreSQL dialect to inspect generated SQL and params.
        compiled=query.compile(dialect=postgresql.dialect())
        # Confirm the compiled statement registers the 'semantic_query' bind parameter.
        self.assertIn('semantic_query',compiled.params)
        # Confirm pgvector CAST syntax is emitted and 'semantic_query' is present in execute() params.
        self.assertIn('CAST(%(semantic_query)s AS vector)',str(compiled));self.assertIn('semantic_query',params)

# Allow running this test file directly via `python tests/test_semantic_answer_reuse.py`.
if __name__=='__main__':unittest.main()

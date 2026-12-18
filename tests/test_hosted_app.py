# ==============================================================================
# File: tests/test_hosted_app.py
# What this file does in our project:
#   This file is the end-to-end FastAPI integration test suite for our hosted
#   backend application (`backend/main.py`) backed by a fresh temporary SQLite
#   database.
# What it is responsible for:
#   It exercises user registration, invitations, multi-tenant org isolation,
#   team answer caching, manual review/token-allowance balances, prompt analysis
#   and compression, semantic vector similarity and org-scoped encryption keys,
#   OTEL telemetry ingestion/carbon reporting, learned model routing + billing
#   reconciliation, device pairing/one-click/desktop authorization flows,
#   portable installer downloads, currency switching, and role-based access
#   control (RBAC) across owner/admin/finance/dept-head/team-lead/member roles.
# ==============================================================================

"""Integration tests against a fresh SQLite database. No real AI traffic or production credentials."""
# Import os for environment setup, sys for import paths, unittest for assertions, tempfile for isolated DB storage, time for nanosecond timestamps, json for serialization, and hashlib (standard library support).
import os, sys, unittest, tempfile, time, json, hashlib
# Import Path to build OS-independent paths to backend/ and integration/.
from pathlib import Path
# Import patch from unittest.mock to replace Redis clients, encoders, pricing functions, and FX rates in isolated tests.
from unittest.mock import patch
# Resolve the repository root and prepend backend/ and integration/ to sys.path before importing application modules.
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'));sys.path.insert(0,str(ROOT/'integration'))
# Create a dedicated temporary directory, point DATABASE_URL to a fresh SQLite file inside it, and unset REDIS_URL so tests run without external services.
_TEMP=tempfile.TemporaryDirectory();os.environ['DATABASE_URL']='sqlite:///'+str(Path(_TEMP.name)/'test.db');os.environ.pop('REDIS_URL',None)
# Import FastAPI's TestClient to issue in-process HTTP requests against the ASGI app.
from fastapi.testclient import TestClient
# Import the FastAPI application instance configured against our temporary SQLite database.
from main import app
# Import SQLAlchemy engine and core tables (prompts, events) for direct DB verification and fixture setup/cleanup.
from store import engine,prompts,events
# Import SQLAlchemy's select helper for querying database rows directly in privacy assertions.
from sqlalchemy import select
# Import features() from integration/ to build realistic client-side prompt feature payloads.
from features import features
# Import fingerprint() to compute deterministic prompt hashes matching client behavior.
from analysis_rules import fingerprint
# Import cost() to unit-test telemetry cost calculations when optional cache prices are None.
from telemetry import cost

# Main integration test suite covering core hosted backend APIs, auth flows, analysis, telemetry, and device onboarding.
class HostedTests(unittest.TestCase):
    # Provision two separate organizations (owner + invited member in org 1, and another owner in org 2) and device tokens once for the test class.
    @classmethod
    def setUpClass(cls):
        # Enter the TestClient context so FastAPI startup/shutdown lifespan hooks run properly, and define a shared valid test password.
        cls.client=TestClient(app);cls.client.__enter__();cls.pw='test-long-password'
        # Helper function to register either a new organization owner or an invited member and assert HTTP 200.
        def reg(email,name,org=None,invite=None):
            # Build registration JSON with organisation name for new orgs or invite code for joining an existing org, then POST to /api/register.
            body={'email':email,'password':cls.pw,'name':name};body.update({'organisation':org} if org else {'invite':invite});r=cls.client.post('/api/register',json=body);assert r.status_code==200,r.text;return r.json()
        # Register 'owner@example.com' as owner of 'Team test' and 'other@example.com' as owner of a separate org 'Other company'.
        cls.admin=reg('owner@example.com','Owner','Team test');cls.other=reg('other@example.com','Other','Other company')
        # Pre-compute Bearer Authorization headers for both organization owners.
        cls.ah=cls.headers(cls.admin);cls.oh=cls.headers(cls.other)
        # Have the first org owner create an invitation for 'member@example.com' placed in Engineering / Backend.
        invite=cls.client.post('/api/invitations',headers=cls.ah,json={'email':'member@example.com','department':'Engineering','team':'Backend'});assert invite.status_code==200,invite.text
        # Extract the generated invite code, register the invited member, and store their web session Authorization header.
        cls.code=invite.json()['invite'];cls.member=reg('member@example.com','Member',invite=cls.code);cls.mh=cls.headers(cls.member)
        # Helper function to log in as a 'device' session (used by IDE hooks/CLI workers) and return its Bearer header.
        def dev(email):
            # Authenticate against /api/login with kind='device' and return the Authorization header dict.
            r=cls.client.post('/api/login',json={'email':email,'password':cls.pw,'kind':'device','label':'Test laptop'});assert r.status_code==200,r.text;return cls.headers(r.json())
        # Create device-scoped headers for the member, the second org's owner, and the first org's owner.
        cls.dh=dev('member@example.com');cls.od=dev('other@example.com');cls.ad=dev('owner@example.com')
        # Define baseline org settings with a $100 budget and cross-user prompt matching disabled by default.
        cls.settings={'budget_usd':100,'cross_user_repetition':False}
        # Persist the baseline settings for 'Team test' via PUT /api/settings and verify HTTP 200.
        r=cls.client.put('/api/settings',headers=cls.ah,json=cls.settings);assert r.status_code==200,r.text
    # Cleanly exit the TestClient context manager after all HostedTests methods finish.
    @classmethod
    def tearDownClass(cls):cls.client.__exit__(None,None,None)
    # Build the standard HTTP Bearer Authorization header dictionary from a login/register response payload.
    @staticmethod
    def headers(obj):return {'Authorization':'Bearer '+obj['token']}
    # Verify auth guards (401/403), single-use invite enforcement, department assignment, and cross-org isolation (404).
    def test_01_registration_invite_and_isolation(self):
        # Unauthenticated dashboard requests must be rejected with 401 Unauthorized.
        self.assertEqual(self.client.get('/api/dashboard').status_code,401)
        # Regular members cannot list all organization members (403 Forbidden).
        self.assertEqual(self.client.get('/api/members',headers=self.mh).status_code,403)
        # First org owner sees 2 members (owner + invited member).
        self.assertEqual(len(self.client.get('/api/members',headers=self.ah).json()),2)
        # Second org owner sees only 1 member (proving multi-tenant isolation).
        self.assertEqual(len(self.client.get('/api/members',headers=self.oh).json()),1)
        # Device token for the invited member reports the department ('Engineering') from their invitation.
        self.assertEqual(self.client.get('/api/me',headers=self.dh).json()['department'],'Engineering')
        # Reusing the already-consumed invite code for another registration fails with 400 Bad Request.
        self.assertEqual(self.client.post('/api/register',json={'name':'Third','email':'member@example.com','password':self.pw,'invite':self.code}).status_code,400)
        # Regular members cannot modify org settings (403 Forbidden).
        self.assertEqual(self.client.put('/api/settings',headers=self.mh,json={}).status_code,403)
        # Device tokens are restricted from web dashboard endpoints (403 Forbidden).
        self.assertEqual(self.client.get('/api/dashboard',headers=self.dh).status_code,403)
        # An owner from another organization cannot patch a member outside their org (returns 404 Not Found).
        self.assertEqual(self.client.patch('/api/members/'+self.member['user']['id'],headers=self.oh,json={'department':'x','team':'x'}).status_code,404)
    # Verify approved team-answer caching: lock-guarded Redis population on repeat lookup and immediate invalidation on deletion.
    def test_review_answer_cache(self):
        # Import MagicMock locally to simulate a Redis client without needing a running Redis server.
        from unittest.mock import MagicMock
        # Build a review request payload with prompt, handbook context, consent, and matching enabled.
        data=dict(prompt="What is the process for code reviews?",context="handbook/v2",platform="custom",model="test",matching=True,consent=True)
        # Read the second org user's metadata so the published team answer targets their org/department/team.
        user=self.other["user"]
        # Build the team-answer publication payload tied to the prompt's fingerprint and handbook context.
        publication=dict(fingerprint=fingerprint(data["prompt"]),context=data["context"],consent=True,department=user["department"],team=user["team"],answer="Ask the team lead.",lifetime_hours=1)
        # Create a mock Redis client to observe cache.get, cache.set (distributed lock/counter), and cache.setex calls.
        cache=MagicMock()
        # Simulate an initial Redis cache miss on get().
        cache.get.return_value=None
        # Simulate cache.set succeeding (True) on the first repeat check and returning None/falsy on the second to trigger cache population.
        cache.set.side_effect=[True,None]
        # Use try/finally to ensure cross_user_repetition is always restored to False even if an assertion fails.
        try:
            # Enable cross-user repetition for the second organization so team answers can be shared and looked up.
            self.client.put("/api/settings",headers=self.oh,json={"cross_user_repetition":True})
            # Publish the approved team answer via POST /api/team-answers.
            r=self.client.post("/api/team-answers",headers=self.oh,json=publication)
            # Confirm publication succeeded with HTTP 200.
            self.assertEqual(r.status_code,200,r.text)
            # Helper to submit a /api/review request and extract the returned cached answer field.
            def lookup():return self.client.post("/api/review",headers=self.oh,json=data).json()["answer"]
            # Patch function.redis_client with our mock Redis client while performing lookups and deletion.
            with patch("function.redis_client",cache):
                # First lookup hits the DB and returns the published answer.
                self.assertEqual(lookup(),publication["answer"])
                # First lookup does not yet warm the 'ar:approved-current:' Redis key because cache.set returned True (initial gate).
                self.assertFalse(any(call.args[0].startswith("ar:approved-current:") for call in cache.setex.call_args_list))
                # Second lookup returns the same approved answer and populates the Redis cache.
                self.assertEqual(lookup(),publication["answer"])
                # Confirm 'ar:approved-current:' was now written to Redis via setex.
                self.assertTrue(any(call.args[0].startswith("ar:approved-current:") for call in cache.setex.call_args_list))
                # Capture the JSON string stored in Redis so we can feed it back on a simulated Redis cache hit.
                cached=next(call.args[2] for call in cache.setex.call_args_list if call.args[0].startswith("ar:approved-current:"))
                # Verify the serialized Redis value contains the expected answer text.
                self.assertEqual(json.loads(cached)["answer"],publication["answer"])
                # Delete the published team answer from the authoritative database.
                self.client.delete("/api/team-answers/"+r.json()["id"],headers=self.oh)
                # Force the mock Redis client to return the stale cached JSON to prove the backend validates against live DB state.
                cache.get.return_value=cached
                # Confirm lookup returns None after deletion even when Redis still holds the stale cached entry.
                self.assertIsNone(lookup())
        # Restore the organization's cross_user_repetition setting after the test finishes.
        finally:
            # Reset cross_user_repetition back to False so subsequent tests see clean defaults.
            self.client.put("/api/settings",headers=self.oh,json={"cross_user_repetition":False})

    # Verify monthly token allocation settings, dashboard usage_balance modes, manual prompt review, and decision ownership checks.
    def test_manual_review_and_balance(self):
        # Use the second organization's owner header so we don't mutate the first org's settings.
        org=self.oh
        # Helper to fetch the dashboard's usage_balance summary block with optional query filters (e.g. ?dept=...).
        def summary(headers,suffix=""):
            # Request /api/dashboard and return summary.usage_balance.
            return self.client.get("/api/dashboard"+suffix,headers=headers).json()["summary"]["usage_balance"]
        # Use try/finally to clear monthly_token_allowance after the test.
        try:
            # Configure a 10,000 monthly token allocation on the org and verify HTTP 200.
            self.assertEqual(self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":10000}).status_code,200)
            # Confirm GET /api/settings reflects the saved 10,000 token allowance.
            self.assertEqual(self.client.get("/api/settings",headers=org).json()["monthly_token_allowance"],10000)
            # Confirm the org-wide dashboard switches usage_balance mode to 'token_allocation'.
            self.assertEqual(summary(org)["mode"],"token_allocation")
            # Confirm the dashboard reports the configured 10,000 token_limit.
            self.assertEqual(summary(org)["token_limit"],10000)
            # Confirm renews_at is formatted as a UTC midnight ISO-8601 timestamp.
            self.assertTrue(summary(org)["renews_at"].endswith("T00:00:00+00:00"))
            # Confirm filtering by a specific department falls back to 'usage_only' mode (since allowance is org-level).
            self.assertEqual(summary(org,"?dept=Administration")["mode"],"usage_only")
            # Confirm the first org (which has no allowance set) remains in 'usage_only' mode.
            self.assertEqual(summary(self.mh)["mode"],"usage_only")
            # Confirm setting a zero monthly_token_allowance is rejected with 422 validation error.
            self.assertEqual(self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":0}).status_code,422)
            # Build a manual review payload comparing a verbose prompt against a shorter revision on an unpriced 'example' model.
            request=dict(prompt="Please explain list comprehensions in Python",revision="Explain comprehensions",model="example",platform="custom",consent=True)
            # Submit the manual review request as the second org owner.
            r=self.client.post("/api/review",headers=org,json=request)
            # Confirm HTTP 200 success.
            self.assertEqual(r.status_code,200,r.text)
            # Confirm the revised prompt uses fewer tokens than the original prompt.
            self.assertLess(r.json()["revised"],r.json()["original"])
            # Confirm unpriced model 'example' reports None for original price rather than fabricating a cost.
            self.assertIsNone(r.json()["prices"][0]["original"])
            # Confirm a device token cannot call the web-only /api/review endpoint (403 Forbidden).
            self.assertEqual(self.client.post("/api/review",headers=self.od,json=request).status_code,403)
            # Extract the first generated finding from the review report.
            f=r.json()["report"]["findings"][0]
            # Prepare a review decision payload marking that finding as accepted_manual.
            body={"ids":[f["id"]],"decision":"accepted_manual"}
            # Confirm another org (self.ah) updates 0 rows, the owning org updates 1 row, and a duplicate decision updates 0 rows.
            for who,expected in [(self.ah,0),(org,1),(org,0)]:
                # POST /api/review/decision and assert the expected updated count.
                self.assertEqual(self.client.post("/api/review/decision",headers=who,json=body).json()["updated"],expected)
        # Clean up the monthly_token_allowance setting when the test exits.
        finally:
            # Reset monthly_token_allowance back to None.
            self.client.put("/api/settings",headers=org,json={"monthly_token_allowance":None})

    # Verify manual before/after receipt comparison only works for the event owner and accurately computes token/CO2 deltas.
    def test_manual_receipt_privacy(self):
        # Import timestamp/UUID helpers and SQLAlchemy insert/delete builders for inserting synthetic inference events.
        from store import ts,uid
        from sqlalchemy import insert,delete
        # Generate two unique event IDs representing a 'before' and 'after' inference event.
        ids=[uid(),uid()]
        # Insert two synthetic inference rows belonging to self.member (100 -> 80 input tokens, 0.1 -> 0.08 CO2 g).
        with engine.begin() as c:
            # Loop over the two IDs so the second event has 20 fewer input tokens and 0.02g less CO2.
            for i,eid in enumerate(ids):
                # Insert the synthetic event directly into the events table.
                c.execute(insert(events).values(id=eid,org_id=self.member["user"]["org_id"],user_id=self.member["user"]["id"],at=ts()-20+i,source="example",kind="inference",failed=False,dept="Engineering",team="Backend",member="Member",details={},input_tokens=100-20*i,output_tokens=10,co2_g=.1-.02*i))
        # Use try/finally to guarantee the synthetic event rows are deleted from the DB afterward.
        try:
            # Build the receipt comparison payload linking the 'before' and 'after' event IDs for the same task.
            body=dict(before=ids[0],after=ids[1],same_task=True)
            # Confirm neither the org owner (self.ah) nor another org (self.oh) can compare another user's private events (404).
            for h in [self.ah,self.oh]:
                # Assert /api/review/receipts hides existence of another user's events with HTTP 404.
                self.assertEqual(self.client.post("/api/review/receipts",headers=h,json=body).status_code,404)
            # Submit the receipt comparison as the owning member and extract the computed difference object.
            delta=self.client.post("/api/review/receipts",headers=self.mh,json=body).json()["difference"]
            # Confirm token savings equals 100 - 80 = 20 tokens.
            self.assertEqual(delta["tokens"],20)
            # Confirm CO2 savings equals 0.10 - 0.08 = 0.02 grams.
            self.assertAlmostEqual(delta["co2_g"],.02)
            # Confirm cost delta is None because source='example' has no verified pricing.
            self.assertIsNone(delta["cost"])
        # Always remove the synthetic test events from the database.
        finally:
            # Delete both inserted event IDs in a transaction.
            with engine.begin() as c:c.execute(delete(events).where(events.c.id.in_(ids)))

    # Verify /api/analyse finding generation, /api/decision ownership & idempotency, exact-hash matching, and raw prompt privacy on dashboards.
    def test_02_analyse_hash_comparison_and_decision(self):
        # Extract privacy-safe client features for a verbose prompt and a shorter compressed proposal on 'mai-code-2-flash', tagged as copilot.
        p='Can you please explain binary search in Python';meta,_=features(p,'session-a','mai-code-2-flash',proposal='explain binary search in Python');meta['platform']='copilot'
        # Submit the feature metadata to /api/analyse using the member's device token.
        r=self.client.post('/api/analyse',headers=self.dh,json=meta);self.assertEqual(r.status_code,200,r.text)
        # Index findings by kind; confirm prompt_compression is suggested while model_switch is not (already on flash).
        found=r.json()['findings'];kinds={f['kind']:f for f in found};self.assertNotIn('model_switch',kinds);self.assertIn('prompt_compression',kinds)
        # Confirm the compression comparison projects positive input token savings and positive USD savings.
        comp=kinds['prompt_compression']['comparison'];self.assertGreater(comp['potential_input_tokens_saved'],0);self.assertGreater(comp['potential_usd_saved'],0)
        # Verify another org's device cannot decide on this finding (updated=0).
        fid=kinds['prompt_compression']['id'];self.assertEqual(self.client.post('/api/decision',headers=self.od,json={'ids':[fid],'decision':'accepted_manual'}).json()['updated'],0)
        # Verify the owning device can mark the finding as accepted_manual (updated=1).
        self.assertEqual(self.client.post('/api/decision',headers=self.dh,json={'ids':[fid],'decision':'accepted_manual'}).json()['updated'],1)
        # Verify a finalized finding cannot be overwritten to 'rejected' afterward (updated=0).
        self.assertEqual(self.client.post('/api/decision',headers=self.dh,json={'ids':[fid],'decision':'rejected'}).json()['updated'],0)
        # Re-submitting the same metadata from the same user now detects an exact repeat ('exact' == True).
        self.assertTrue(self.client.post('/api/analyse',headers=self.dh,json=meta).json()['exact'])
        # Submitting the same metadata from another org does NOT leak cross-org match history ('exact' == False).
        self.assertFalse(self.client.post('/api/analyse',headers=self.od,json=meta).json()['exact'])
        # Confirm the raw prompt text never appears anywhere in the admin dashboard JSON.
        self.assertNotIn(p,json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        # Confirm even the prompt hash is withheld from the admin dashboard JSON for privacy.
        self.assertNotIn(meta['hash'],json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        # Confirm the member's own dashboard shows their finding updated to status='accepted_manual'.
        self.assertTrue(any(x['status']=='accepted_manual' for x in self.client.get('/api/dashboard',headers=self.mh).json()['findings']))
    # Verify /api/compress auth/consent checks, compressor delegation, and that compressed prompts are never stored in prompts history.
    def test_02a_compression_endpoint(self):
        # Construct a repetitive 40-line error log prompt suitable for compression, with consent=True.
        line='ERROR database connection refused';body={'prompt':(line+'\n')*40,'consent':True}
        # Reject unauthenticated compression requests (401).
        self.assertEqual(self.client.post('/api/compress',json=body).status_code,401)
        # Reject web-session owner tokens on device-only /api/compress (403).
        self.assertEqual(self.client.post('/api/compress',headers=self.ah,json=body).status_code,403)
        # Reject requests where consent=False with 422 Unprocessable Entity.
        self.assertEqual(self.client.post('/api/compress',headers=self.dh,json=body|{'consent':False}).status_code,422)
        # Prepare a mocked compression engine output payload.
        result={'proposal':line+'\n… caveman: 39 identical lines elided …\n','engines':['caveman'],'status':'candidate'}
        # Patch compressor.compress so we verify the endpoint calls it with the prompt text and returns its result verbatim.
        with patch('function.compressor.compress',return_value=result) as comp:
            # Call /api/compress with a valid device token and check status 200, JSON equality, and exact mock call args.
            r=self.client.post('/api/compress',headers=self.dh,json=body);self.assertEqual(r.status_code,200);self.assertEqual(r.json(),result);comp.assert_called_once_with(body['prompt'])
        # Confirm /api/compress never stores the prompt fingerprint in the prompts table.
        with engine.connect() as c:self.assertFalse(c.execute(select(prompts.c.id).where(prompts.c.hash==fingerprint(body['prompt']))).first())
    # Verify vector similarity search identifies near-duplicate prompts as 'semantic_candidate' without falsely claiming an exact match.
    def test_03_vector_similarity(self):
        # Generate prompt features and attach a normalized 384-D unit embedding along the 0th axis.
        meta,_=features('Explain bubble sort','semantic-session','expensive');meta.update(embedding_kind='minilm-v2',embedding=[1.0]+[0.0]*383)
        # Store the first prompt's embedding in the backend via /api/analyse.
        self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=meta).status_code,200)
        # Change the prompt hash to a rephrased prompt and set a nearby vector (cosine similarity = 0.95).
        meta['hash']=fingerprint('Describe bubble sorting');meta['embedding']=[.95,.31225]+[0.0]*382
        # Clear any custom MATCH_SIMILARITY_THRESHOLD env override so default similarity rules apply, then analyse the second prompt.
        with patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':''}):r=self.client.post('/api/analyse',headers=self.dh,json=meta)
        # Confirm 200 OK, 'semantic_candidate' finding is emitted, nearest_similarity > 0.9, and exact similarity threshold auto-match is None.
        self.assertEqual(r.status_code,200,r.text);self.assertIn('semantic_candidate',[x['kind'] for x in r.json()['findings']]);self.assertGreater(r.json()['nearest_similarity'],.9);self.assertIsNone(r.json()['similarity'])
    # Verify org-scoped matching, server-side semantic encoding when consent+text are provided, and keyed HMAC prompt digests.
    def test_03a_org_match_scope_and_encryption_key(self):
        # Import the server-side semantic encoder and keyed digest helper to inspect DB scoping behavior.
        from function import semantic_encoder
        from security import prompt_match_digest
        # Define a sample prompt and extract base privacy-safe client features.
        p='Compare marine ecosystems and coral reef habitats.'
        base,_=features(p,'org-match-session','expensive')
        # Add matching_consent=True and semantic_text so the server encodes embeddings for org-level matching.
        body=base|{'matching_consent':True,'semantic_text':p,'embedding_kind':'none','embedding':[]}
        # Enable cross_user_repetition on the first org so members share org-scoped match history.
        self.assertEqual(self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':True}).status_code,200)
        # Use try/finally to ensure cross_user_repetition is turned back off after the test.
        try:
            # Patch semantic_encoder.encode so we can verify it runs once on insert and not unnecessarily on duplicate match.
            with patch.object(semantic_encoder,'encode',return_value=[1.0]+[0.0]*383) as enc:
                # Member submits the prompt first: not an exact repeat yet, and match_scope is 'organisation'.
                first=self.client.post('/api/analyse',headers=self.dh,json=body).json()
                self.assertFalse(first['exact']);self.assertEqual(first['match_scope'],'organisation')
                # Same org's admin/owner submits the same prompt: matches across users ('exact' == True), and encoder wasn't called a second time.
                second=self.client.post('/api/analyse',headers=self.ad,json=body).json()
                self.assertTrue(second['exact']);self.assertEqual(enc.call_count,1)
                # Another org's device submitting the same prompt sees exact=False (strict multi-tenant key isolation).
                self.assertFalse(self.client.post('/api/analyse',headers=self.od,json=body).json()['exact'])
                # Submitting without matching_consent/semantic_text falls back to match_scope='private' and does not match the org entry.
                private=self.client.post('/api/analyse',headers=self.ad,json=base).json()
                self.assertFalse(private['exact']);self.assertEqual(private['match_scope'],'private')
                # Sending semantic_text whose fingerprint disagrees with meta['hash'] must be rejected with 422 tampering protection.
                altered=body|{'semantic_text':'a different prompt'}
                self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=altered).status_code,422)
            # Inspect the database directly to verify the raw client hash is NOT stored and an org-keyed shared digest IS stored.
            with engine.connect() as c:
                # Confirm the unkeyed prompt hash does not exist in prompts.hash.
                self.assertIsNone(c.execute(select(prompts.c.id).where(prompts.c.hash==base['hash'])).first())
                # Compute the expected org-scoped keyed digest and confirm it exists with shared=True.
                expected=prompt_match_digest('org:'+self.admin['user']['org_id'],base['hash'])
                self.assertTrue(c.execute(select(prompts.c.id).where(prompts.c.hash==expected,prompts.c.shared==True)).first())
            # Confirm two different organizations produce completely different match digests for the exact same prompt hash.
            self.assertNotEqual(prompt_match_digest('org:'+self.admin['user']['org_id'],base['hash']),prompt_match_digest('org:'+self.other['user']['org_id'],base['hash']))
        # Restore cross_user_repetition to False for the first organization.
        finally:self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':False})
    # Verify cross-member semantic candidate detection and confirm deleting matching history clears matches even if Redis hints linger.
    def test_03b_cross_member_semantic_review(self):
        # Import the server-side semantic encoder so we can supply controlled near-collinear embeddings.
        from function import semantic_encoder
        # Enable org-wide cross-user repetition for the first organization.
        self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':True})
        # Use try/finally to reset cross_user_repetition afterward.
        try:
            # Define two semantically similar prompts about the moon's surface.
            p='Describe the surface of the moon';q='Explain lunar surface features'
            # Helper to build an org-consented /api/analyse payload for a given prompt string.
            def body(value):
                # Compute client features and attach consent + semantic_text for server-side encoding.
                meta,_=features(value,'org-semantic-test','expensive');return meta|{'matching_consent':True,'semantic_text':value,'embedding_kind':'none','embedding':[]}
            # Define two unit vectors with dot product 0.96 so the second prompt triggers semantic_candidate.
            v=[0.,1.]+[0.]*382;w=[0.,.96,.28]+[0.]*381
            # Patch semantic_encoder.encode to yield v then w, and clear MATCH_SIMILARITY_THRESHOLD env var.
            with patch.object(semantic_encoder,'encode',side_effect=[v,w]),patch.dict(os.environ,{'MATCH_SIMILARITY_THRESHOLD':''}):
                # Member submits prompt p; verify 200 OK.
                self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=body(p)).status_code,200)
                # Org owner submits rephrased prompt q; verify semantic_candidate finding with nearest_similarity ~= 0.96.
                result=self.client.post('/api/analyse',headers=self.ad,json=body(q)).json()
                self.assertFalse(result['exact']);self.assertAlmostEqual(result['nearest_similarity'],.96,places=3)
                self.assertIsNone(result['similarity']);self.assertIn('semantic_candidate',[x['kind'] for x in result['findings']])
            # A deletion removes authoritative history even if Redis has a stale hint.
            # Build a unique prompt payload, store it via /api/analyse, then delete the user's matching history.
            unique=body('Deletion fixture: diagram of a bicycle gear assembly')
            self.client.post('/api/analyse',headers=self.dh,json=unique)
            deleted=self.client.delete('/api/matching/history',headers=self.dh);self.assertEqual(deleted.status_code,200)
            # Even when Redis cache_get falsely returns '1' (a stale hit), /api/analyse must still report exact=False because DB history is gone.
            with patch('function.cache_get',return_value='1'):
                result=self.client.post('/api/analyse',headers=self.ad,json=unique).json();self.assertFalse(result['exact'])
        # Always restore cross_user_repetition to False.
        finally:self.client.put('/api/settings',headers=self.ah,json={'cross_user_repetition':False})
    # Verify sensitive prompts (containing secrets/passwords) strip embeddings, trigger a 'redaction' finding, never persist hashes, and reject raw prompt fields.
    def test_04_sensitive_and_strict_metadata(self):
        # Extract features for a prompt containing a password; verify client marks sensitive=True and omits embeddings.
        text='Explain the password: SuperSecret123';meta,_=features(text,'private-session','expensive');self.assertTrue(meta['sensitive']);self.assertEqual(meta['embedding'],[])
        # Submit the sensitive metadata to /api/analyse and confirm a 'redaction' finding is returned.
        r=self.client.post('/api/analyse',headers=self.dh,json=meta);self.assertEqual(r.status_code,200,r.text);self.assertIn('redaction',[x['kind'] for x in r.json()['findings']]);
        # Confirm the sensitive prompt's hash was never saved to the prompts table.
        with engine.connect() as c:self.assertFalse(c.execute(select(prompts.c.id).where(prompts.c.hash==meta['hash'])).first())
        # Confirm /api/analyse strictly rejects payloads that include a raw 'prompt' field (422 privacy validation error).
        self.assertEqual(self.client.post('/api/analyse',headers=self.dh,json=meta|{'prompt':text}).status_code,422)
    # Verify OpenTelemetry /otel/v1/traces auth, duplicate span deduplication, spoofed identity rejection, token/USD/CO2 accounting, and org isolation.
    def test_05_telemetry_identity_and_billing(self):
        # Helper to format an OpenTelemetry key-value attribute dictionary using intValue or stringValue.
        def attr(k,v):return {'key':k,'value':{'intValue' if isinstance(v,int) else 'stringValue':v}}
        # Build a single OTLP chat span including spoofed receipt.member and raw gen_ai.prompt attributes that the server must ignore/strip.
        now=str(time.time_ns());span={'name':'chat model','traceId':'ab'*16,'spanId':'bc'*8,'startTimeUnixNano':now,'attributes':[attr('gen_ai.response.model','mai-code-2-flash'),attr('gen_ai.usage.input_tokens',1000),attr('gen_ai.usage.output_tokens',200),attr('gen_ai.usage.cache_read.input_tokens',0),attr('gen_ai.usage.cache_write.input_tokens',0),attr('receipt.member','Spoofed identity'),attr('gen_ai.prompt','Raw prompt should not persist')]}
        # Wrap the span in an OTLP resourceSpans document that also attempts to spoof receipt.org='Other company'.
        doc={'resourceSpans':[{'resource':{'attributes':[attr('service.name','copilot-chat'),attr('receipt.org','Other company')]},'scopeSpans':[{'spans':[span]}]}]}
        # Unauthenticated OTEL ingestion must fail with 401.
        self.assertEqual(self.client.post('/otel/v1/traces',json=doc).status_code,401)
        # Web session tokens cannot ingest OTEL traces directly (device token required -> 403).
        self.assertEqual(self.client.post('/otel/v1/traces',headers=self.ah,json=doc).status_code,403)
        # Post the exact same trace twice from the member's device to confirm idempotent deduplication by traceId+spanId.
        for _ in range(2):self.assertEqual(self.client.post('/otel/v1/traces',headers=self.dh,json=doc).status_code,200)
        # Check the first org's dashboard: 1 deduplicated call, 1200 tokens, expected USD/CO2, real Member/Engineering identity, no spoofed/raw prompt leaks, and 0 calls in the other org.
        r=self.client.get('/api/dashboard',headers=self.ah).json();self.assertEqual(r['summary']['calls'],1);self.assertEqual(r['summary']['tokens'],1200);self.assertAlmostEqual(r['summary']['estimated_usd'],.0001);self.assertAlmostEqual(r['summary']['co2_g'],1200/1e6*(2.4/10500*1000)*.435*1000);self.assertEqual(r['groups'][0]['member'],'Member');self.assertEqual(r['groups'][0]['dept'],'Engineering');self.assertNotIn('Spoofed identity',json.dumps(r));self.assertNotIn('Raw prompt should not persist',json.dumps(r));self.assertEqual(self.client.get('/api/dashboard',headers=self.oh).json()['summary']['calls'],0)
        # Confirm the member's own dashboard also sees 1 recorded telemetry call.
        self.assertEqual(self.client.get('/api/dashboard',headers=self.mh).json()['summary']['calls'],1)
        # Confirm confirmed_savings stays 'not_verified' until reconciled with execution/billing evidence.
        self.assertEqual(r['confirmed_savings']['status'],'not_verified')
    # Verify /api/carbon aggregates all rows (beyond the 200-row history cap), tracks partial carbon coverage, enforces permissions, and isolates orgs/members.
    def test_05a_carbon_report(self):
        # Import SQLAlchemy insert/delete and store helpers to insert 205 synthetic telemetry events in bulk.
        from sqlalchemy import insert,delete
        from store import uid,ts
        # Add >200 rows to prove aggregate totals are not the bounded history.
        # Keep track of inserted event IDs for guaranteed cleanup in finally.
        ids=[]
        # Wrap bulk DB setup and assertions in try/finally so test events are always cleaned up.
        try:
            # Open a DB transaction and batch-insert 205 inference events (the first row intentionally omits co2_g/energy_kwh to test partial coverage).
            with engine.begin() as c:
                # Accumulate all 205 event dictionaries before executing one bulk insert.
                batch=[]
                # Loop 205 times with slightly decreasing timestamps so history ordering is deterministic.
                for i in range(205):
                    # Generate a unique event ID, record it for cleanup, and append the synthetic event row.
                    id=uid();ids.append(id);batch.append(dict(id=id,org_id=self.admin['user']['org_id'],user_id=self.member['user']['id'],at=ts()-60-i,kind='inference',source='fixture',model='report-fixture',dept='Engineering',team='Backend',member='Member',details={},failed=False,input_tokens=10,output_tokens=2,co2_g=None if i==0 else .01,energy_kwh=None if i==0 else .001,estimated_usd=None))
                # Insert all 205 rows into the events table in one statement.
                c.execute(insert(events),batch)
            # Confirm /api/carbon rejects unauthenticated callers (401) and device tokens (403), and validates period query params (422).
            self.assertEqual(self.client.get('/api/carbon').status_code,401)
            self.assertEqual(self.client.get('/api/carbon',headers=self.dh).status_code,403)
            self.assertEqual(self.client.get('/api/carbon?period=invalid',headers=self.ah).status_code,422)
            # Query the weekly carbon report as the first org's owner.
            d=self.client.get('/api/carbon?period=weekly',headers=self.ah).json()
            # Confirm summary counts all >=205 calls while history is capped at 200 rows.
            self.assertGreaterEqual(d['summary']['calls'],205);self.assertEqual(len(d['history']),200)
            # Locate the 'report-fixture' model breakdown entry.
            fixture=next(m for m in d['models'] if m['model']=='report-fixture')
            # Confirm 205 total calls but only 204 with carbon_coverage (since row 0 had co2_g=None).
            self.assertEqual(fixture['calls'],205);self.assertEqual(fixture['carbon_coverage'],204)
            # Confirm total CO2 is 204 * 0.01 = 2.04g and unpriced fixture has estimated_usd=None.
            self.assertAlmostEqual(fixture['co2_g'],2.04);self.assertIsNone(fixture['estimated_usd'])
            # Confirm unverified organization share and confirmed carbon savings remain None.
            self.assertIsNone(d['organisation_share_percent']);self.assertIsNone(d['confirmed_carbon_savings'])
            # Confirm trend bucket call counts sum up to the summary total calls.
            self.assertEqual(sum(r['calls'] for r in d['trend']),d['summary']['calls'])
            # Filtering by a non-existent department returns 0 calls.
            self.assertEqual(self.client.get('/api/carbon?dept=invalid',headers=self.ah).json()['summary']['calls'],0)
            # Second org sees 0 calls and None CO2 (strict org isolation).
            other=self.client.get('/api/carbon',headers=self.oh).json();self.assertEqual(other['summary']['calls'],0);self.assertIsNone(other['summary']['co2_g'])
            # Member querying daily report sees their own >=205 calls without org-level share percentage.
            member=self.client.get('/api/carbon?period=daily',headers=self.mh).json();self.assertGreaterEqual(member['summary']['calls'],205);self.assertIsNone(member['organisation_share_percent'])
            # Member querying ?member=<other_org_user_id> cannot view another user's data (0 calls).
            self.assertEqual(self.client.get('/api/carbon?member='+self.other['user']['id'],headers=self.mh).json()['summary']['calls'],0)
        # Delete all 205 fixture rows so subsequent tests start with clean event totals.
        finally:
            # Remove every synthetic event ID inserted in this test.
            with engine.begin() as c:c.execute(delete(events).where(events.c.id.in_(ids)))
    # Verify department-scoped carbon receipts and dynamic elevation when a member is temporarily promoted to the 'finance' role.
    def test_05b_scoped_receipts(self):
        # Import SQLAlchemy helpers and store tables for inserting scoped events and updating a user's role.
        from sqlalchemy import insert,delete,update
        from store import users,uid,ts
        # Build three fixture inference events across Research (org 1 owner), Engineering (org 1 member), and Other (org 2).
        rows=[]
        for user,department,inp,out,co2,usd in [(self.admin['user'],'Research',40,10,.5,.02),(self.member['user'],'Engineering',100,20,None,None),(self.other['user'],'Other',999,999,9,9)]:
            # Append each synthetic event row to the batch list.
            rows.append(dict(id=uid(),org_id=user['org_id'],user_id=user['id'],at=ts()-1,kind='inference',source='fixture',model='scope-fixture',dept=department,team='Test',member=user['name'],details={},failed=False,input_tokens=inp,output_tokens=out,co2_g=co2,estimated_usd=usd))
        # Use try/finally to restore the member's role and delete all fixture events afterward.
        try:
            # Insert the three scoped events into the database.
            with engine.begin() as c:c.execute(insert(events),rows)
            # Helper to request GET /api/carbon for a given period/dept and assert HTTP 200.
            def report(headers,dept=''):
                # Call /api/carbon with daily period and optional department filter, returning parsed JSON.
                response=self.client.get('/api/carbon',params={'period':'daily','dept':dept},headers=headers)
                self.assertEqual(response.status_code,200,response.text);return response.json()
            # Fetch org-wide, Research-filtered, and Engineering-filtered reports as the org 1 owner.
            org=report(self.ah);dept=report(self.ah,'Research');eng=report(self.ah,'Engineering')
            # Confirm department breakdown call counts sum to the org total.
            self.assertEqual(sum(x['calls'] for x in org['departments']),org['summary']['calls'])
            # Confirm department breakdown input_tokens sum to the org total.
            self.assertEqual(sum(x['input_tokens'] or 0 for x in org['departments']),org['summary']['input_tokens'])
            # Confirm the Research department report shows exact token, CO2, and USD totals from the Research event.
            self.assertEqual(dept['summary']['input_tokens'],40);self.assertEqual(dept['summary']['output_tokens'],10)
            self.assertAlmostEqual(dept['summary']['co2_g'],.5);self.assertAlmostEqual(dept['summary']['estimated_usd'],.02)
            # Confirm department_options lists org 1's 'Research' but excludes org 2's 'Other'.
            self.assertIn('Research',org['department_options']);self.assertNotIn('Other',org['department_options'])
            # As a regular member in Engineering, querying Research returns 0 calls and omits Research from department_options.
            self.assertEqual(report(self.mh,'Research')['summary']['calls'],0)
            self.assertNotIn('Research',report(self.mh)['department_options'])
            # Second org owner sees their own 'Other' event (999 input tokens) and 0 calls when filtering by 'Research'.
            self.assertEqual(report(self.oh,'Other')['summary']['input_tokens'],999)
            self.assertEqual(report(self.oh,'Research')['summary']['calls'],0)
            # Confirm Engineering + Research call counts equal the org total.
            self.assertEqual(eng['summary']['calls']+dept['summary']['calls'],org['summary']['calls'])
            # Promote the member to 'finance' directly in DB and verify they now gain org-wide carbon report visibility (including Research).
            with engine.begin() as c:c.execute(update(users).where(users.c.id==self.member['user']['id']).values(role='finance'))
            self.assertEqual(report(self.mh)['summary']['calls'],org['summary']['calls'])
            self.assertEqual(report(self.mh,'Research')['summary']['input_tokens'],40)
        # Always revert the member's role to 'member' and delete the three fixture events.
        finally:
            # Execute role restoration and event cleanup in a single DB transaction.
            with engine.begin() as c:
                c.execute(update(users).where(users.c.id==self.member['user']['id']).values(role='member'))
                c.execute(delete(events).where(events.c.id.in_([r['id'] for r in rows])))
    # Verify /api/tool detects repeated identical tool outputs ('agent_loop') and redundant pre-call lookups ('redundant_tool').
    def test_06_tool_loops(self):
        # Build a hashed tool_post payload representing a 'Read' tool call with a fixed result hash.
        data={'kind':'tool_post','session':fingerprint('loop-test'),'hash':fingerprint('tool'),'result_hash':fingerprint('result'),'tool':'Read'}
        # Post the identical tool execution three consecutive times to trigger the agent_loop detector.
        for _ in range(3):r=self.client.post('/api/tool',headers=self.dh,json=data)
        # Confirm 'agent_loop' is reported, then send a matching tool_pre call and confirm 'redundant_tool' is flagged.
        self.assertIn('agent_loop',[x['kind'] for x in r.json()['findings']]);r=self.client.post('/api/tool',headers=self.dh,json=data|{'kind':'tool_pre','result_hash':None});self.assertIn('redundant_tool',[x['kind'] for x in r.json()['findings']])
    # Verify device pairing codes, learned model-switch routing recommendations, SDK execution receipts, billing reconciliation, and routing safety guards.
    def test_06a_pair_and_learned_route(self):
        # Import router so we can patch its score and git/model revision hash cleanly.
        from function import router
        # Define a 40-character dummy router revision hash and a test evaluation identifier.
        rev='a'*40; eid='fixture-only'
        # Request a one-time pairing code as the member's web session.
        code=self.client.post('/api/devices/pair-code',headers=self.mh).json()['code']
        # Exchange the pairing code for a paired device session and confirm 200 OK.
        paired=self.client.post('/api/devices/pair',json={'code':code,'label':'Test integration'});self.assertEqual(paired.status_code,200)
        # Reusing the same pairing code a second time must fail with 400 Bad Request.
        self.assertEqual(self.client.post('/api/devices/pair',json={'code':code}).status_code,400)
        # Store the paired device's Bearer Authorization header.
        ph=self.headers(paired.json())
        # Helper to construct a model catalogue specification entry for a given capability tier ('strong' or 'small').
        def spec(tier):return {'tier':tier,'billing':'token','context_limit':4096,'capabilities':['text'],'evaluation_id':eid}
        # Build a routing settings payload; attempting to PUT unvalidated routing policies directly via API returns 422.
        cfg=self.settings|{'routing_enabled':True,'model_catalogue':{'custom':{'expensive':spec('strong'),'cheap':spec('small')}},'routing_policies':{'custom':{'small_max':.3,'moderate_max':.7,'evaluation_id':eid,'router_revision':rev}}}
        self.assertEqual(self.client.put('/api/settings',headers=self.ah,json=cfg).status_code,422)
        # Extract client prompt features on an expensive model with routing consent, complete context, and both available models.
        prompt='Summarise a paragraph';meta,_=features(prompt,'routing-test','expensive');meta.update(platform='custom',routing_text=prompt,routing_context_complete=True,routing_consent=True,available_model_ids=['expensive','cheap'])
        # Patch router.score (0.1 -> routes to 'small'/'cheap'), router.revision, central_policy, and current_rates to test full routing + reconciliation.
        with patch.object(router,'score',return_value=.1),patch.object(router,'revision',rev),patch('function.central_policy',return_value={k:cfg[k] for k in ('routing_enabled','model_catalogue','routing_policies')}),patch('function.current_rates',return_value={'expensive':{'input':10,'output':20},'cheap':{'input':2,'output':4}}):
            # Analyse the prompt with the paired device token and verify HTTP 200.
            r=self.client.post('/api/analyse',headers=ph,json=meta);self.assertEqual(r.status_code,200,r.text)
            # Confirm a 'model_switch' finding is emitted with 0 token delta, positive USD savings, and None CO2 savings (custom platform).
            finding=next(f for f in r.json()['findings'] if f['kind']=='model_switch');self.assertEqual(finding['comparison']['potential_input_tokens_saved'],0);self.assertGreater(finding['comparison']['potential_usd_saved'],0);self.assertIsNone(finding['comparison']['potential_co2_g_saved'])
            # Import billing reconciliation function and DB tables to test the lifecycle from estimated -> reconciled verified savings.
            from reconcile import reconcile
            from store import reconciled
            from sqlalchemy import delete
            # Build an SDK execution receipt payload claiming the user executed the recommended 'cheap' model for this finding.
            payload=dict(platform="custom",request_id="billing-test",model="cheap",input_tokens=100,output_tokens=10,finding_id=finding["id"])
            # Patch estimate_usage_cost so baseline 'expensive' costs $0.010 and chosen 'cheap' costs $0.004 ($0.006 estimated savings).
            with patch("execution.estimate_usage_cost",side_effect=lambda row,*args:0.010 if row["model"]=="expensive" else 0.004):
                # Another org's device cannot attach a receipt to this finding (409 Conflict).
                self.assertEqual(self.client.post("/api/sdk/receipt",headers=self.od,json=payload).status_code,409)
                # Owning paired device submits the SDK receipt and receives 200 OK + the created event ID.
                event=self.client.post("/api/sdk/receipt",headers=ph,json=payload)
                self.assertEqual(event.status_code,200,event.text)
                sid=event.json()["id"]
                # Wrap post-receipt assertions in try/finally to delete the reconciled and event rows afterward.
                try:
                    # Resending the exact same SDK receipt is detected as an idempotent duplicate.
                    self.assertTrue(self.client.post("/api/sdk/receipt",headers=ph,json=payload).json()["duplicate"])
                    # Helper to read the member dashboard's confirmed_savings summary object.
                    def savings():return self.client.get("/api/dashboard",headers=self.mh).json()["confirmed_savings"]
                    # Before billing reconciliation, confirmed_savings reports 'execution_backed_estimate' of $0.006.
                    self.assertEqual(savings()["status"],"execution_backed_estimate")
                    self.assertAlmostEqual(savings()["usd"],0.006)
                    # Build a reviewed invoice reconciliation record showing actual charged $0.004 vs baseline $0.009, 150 baseline tokens, and 0.1g CO2 saved.
                    evidence=dict(platform="custom",request_id="billing-test",model="cheap",baseline_model="expensive",currency="USD",reviewed="yes",evidence_ref="test-only",baseline_tokens="150",baseline_co2_g="0.2",actual_co2_g="0.1",baseline_usd="0.009",charged_usd="0.004")
                    # Reconcile the billing evidence and confirm 1 event was matched and updated.
                    self.assertEqual(reconcile([evidence],self.member["user"]["org_id"],"test"),1)
                    # Dashboard confirmed_savings now upgrades to 'verified' with exact reconciled deltas ($0.005 USD, 40 tokens, 0.1g CO2).
                    self.assertAlmostEqual(savings()["usd"],0.005)
                    self.assertEqual(savings()["status"],"verified")
                    self.assertEqual(savings()["tokens"],40)
                    self.assertAlmostEqual(savings()["co2_g"],0.1)
                # Clean up the reconciled and event rows created during the routing test.
                finally:
                    # Delete the reconciled child row first, then the parent event row.
                    with engine.begin() as conn:
                        conn.execute(delete(reconciled).where(reconciled.c.event_id==sid))
                        conn.execute(delete(events).where(events.c.id==sid))
            # Verify routing suppresses 'model_switch' whenever consent is missing, context is incomplete, no alternative model exists, platform is unconfigured, or routing_text contains a secret.
            for change in ({'routing_consent':False},{'routing_context_complete':False},{'available_model_ids':['expensive']},{'platform':'unconfigured'},{'routing_text':'password: private123456'}):
                response=self.client.post('/api/analyse',headers=ph,json=meta|change).json();self.assertNotIn('model_switch',[f['kind'] for f in response['findings']])
        # Confirm the routing prompt text never leaks onto the admin dashboard and log out the paired test device.
        self.assertNotIn(prompt,json.dumps(self.client.get('/api/dashboard',headers=self.ah).json()))
        self.client.post('/api/logout',headers=ph,json={})
    # Verify device listing and revocation: another org cannot revoke your device, while the owning member revoking it invalidates its token (401).
    def test_07_device_revoke(self):
        # List the member's active devices, confirm cross-org DELETE does not revoke it, then delete as owner and verify 401 on /api/me.
        r=self.client.get('/api/devices',headers=self.mh).json();self.assertEqual(len(r),1);did=r[0]['id'];self.assertEqual(self.client.delete('/api/devices/'+did,headers=self.oh).status_code,200);self.assertEqual(self.client.get('/api/me',headers=self.dh).status_code,200);self.client.delete('/api/devices/'+did,headers=self.mh);self.assertEqual(self.client.get('/api/me',headers=self.dh).status_code,401)
    # Verify the root path serves the built SPA HTML and its referenced JS asset bundle returns HTTP 200.
    def test_08_static_ui(self):
        # Import re to parse the compiled Vite/React script tag out of index.html.
        import re
        # Fetch the root HTML document.
        page=self.client.get('/')
        # Confirm HTTP 200 for '/'.
        self.assertEqual(page.status_code,200)
        # Extract the hashed /assets/*.js bundle URL from the HTML response.
        script=re.search(r'src="(/assets/[^"]+\.js)"',page.text)
        # Confirm the script tag was found and fetching that JS bundle returns HTTP 200.
        self.assertIsNotNone(script)
        self.assertEqual(self.client.get(script.group(1)).status_code,200)
    # Verify telemetry.cost() handles None values for optional cached_tokens/cache_write prices without raising TypeError.
    def test_09_null_optional_price(self):
        # 100 input tokens * $1/1M + 100 output tokens * $2/1M = $0.0003 when cached/write fields are None.
        self.assertAlmostEqual(cost({'model':'m','input_tokens':100,'output_tokens':100,'cached_tokens':None,'cache_write':None},{'m':{'input':1,'output':2,'cached':None,'write':None}}),.0003)

    # Verify the full PKCE-like one-click connection authorization state machine (start -> claim -> approve -> concurrent-safe exchange -> configured -> logout).
    def test_10_one_click_authorisation(self):
        # Import secrets for PKCE verifiers, s256 for SHA-256 code challenges, and patch to clear in-memory rate-limit attempts.
        import secrets
        from connection_flow import s256
        from unittest.mock import patch
        # Independent session; no interaction with earlier legacy device counts.
        # Reset _attempts so rate limiting from earlier tests cannot interfere with this flow.
        with patch('function._attempts',{}):
            # Only authenticated web sessions may call /api/connect/start (anonymous -> 401, device token -> 403).
            self.assertEqual(self.client.post('/api/connect/start').status_code,401)
            self.assertEqual(self.client.post('/api/connect/start',headers=self.od).status_code,403)
            # Member starts a one-click connection session and gets back connection id + single-use ticket.
            start=self.client.post('/api/connect/start',headers=self.mh);self.assertEqual(start.status_code,200,start.text)
            # Build the connection route and generate a random PKCE verifier + SHA-256 challenge.
            r=start.json();route='/api/connect/'+r['id'];v=secrets.token_urlsafe(32);challenge=s256(v)
            # Another org cannot read connection status (404), and owner cannot approve before the client claims the ticket (409).
            self.assertEqual(self.client.get(route+'/status',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh).status_code,409)
            # Build claim payload; a wrong ticket fails with 409, valid claim succeeds (200), and duplicate claim fails (409).
            body={'ticket':r['ticket'],'challenge':challenge,'label':'Windows VS Code'}
            self.assertEqual(self.client.post(route+'/claim',json=body|{'ticket':secrets.token_urlsafe(32)}).status_code,409)
            self.assertEqual(self.client.post(route+'/claim',json=body).status_code,200)
            self.assertEqual(self.client.post(route+'/claim',json=body).status_code,409)
            # Confirm /status exposes the first 8 chars of the challenge as a human verification code.
            self.assertEqual(self.client.get(route+'/status',headers=self.mh).json()['verification'],challenge[:8])
            # Exchanging before user approval returns state='pending_approval'.
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).json(),{'state':'pending_approval'})
            # Another org cannot approve (404); the owning member approves successfully (200).
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh).status_code,200)
            # Exchanging with a mismatched PKCE verifier is rejected with 403 Forbidden.
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':secrets.token_urlsafe(32)}).status_code,403)
            # Two exchanges cannot issue two tokens, even if concurrent.
            # Run two parallel /exchange requests via ThreadPoolExecutor to prove atomic single-use token issuance (one 200, one 409).
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:self.client.post(route+'/exchange',json={'verifier':v}),range(2)))
            self.assertEqual(sorted(x.status_code for x in responses),[200,409])
            # Extract the single issued device token and construct its Authorization header.
            issued=next(x.json() for x in responses if x.status_code==200);dh=self.headers(issued)
            # Confirm the issued device token belongs to the approving member and has session_kind='device'.
            self.assertEqual(issued['user']['id'],self.member['user']['id'])
            self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device')
            # Confirm the status polling endpoint never leaks the issued bearer token.
            self.assertNotIn('token',self.client.get(route+'/status',headers=self.mh).json())
            # Another device cannot mark this connection configured (409); the newly issued device marks it configured (200).
            self.assertEqual(self.client.post(route+'/configured',headers=self.od).status_code,409)
            self.assertEqual(self.client.post(route+'/configured',headers=dh).status_code,200)
            # Confirm /status reflects 'configured', /v1/traces accepts the new device token, and /api/logout revokes it (401).
            self.assertEqual(self.client.get(route+'/status',headers=self.mh).json()['state'],'configured')
            self.assertEqual(self.client.post('/v1/traces',headers=dh,json={'resourceSpans':[]}).status_code,200)
            self.client.post('/api/logout',headers=dh,json={})
            self.assertEqual(self.client.get('/api/me',headers=dh).status_code,401)

    # Verify one-click connection cancellation, expiration handling, and binding approval to an active non-logged-out web session.
    def test_11_cancel_expiry_and_session_binding(self):
        # Import PKCE challenge helper, connections table + timestamp helper, SQLAlchemy update, and secrets.
        from connection_flow import s256
        from store import connections,ts
        from sqlalchemy import update
        import secrets
        # Clear rate-limit attempts while testing cancel, expiry, and logout-invalidation scenarios.
        with patch('function._attempts',{}):
            # Start and claim a connection, then cancel it and verify exchange is blocked with 409 Conflict.
            r=self.client.post('/api/connect/start',headers=self.ah).json();route='/api/connect/'+r['id'];v=secrets.token_urlsafe(32)
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Cancel test'}).status_code,200)
            self.assertEqual(self.client.post(route+'/cancel',headers=self.ah).status_code,200)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,409)
            # Start a second connection, force its expires column into the past, and verify status='expired' and claim fails with 409.
            r=self.client.post('/api/connect/start',headers=self.ah).json();route='/api/connect/'+r['id']
            with engine.begin() as c:c.execute(update(connections).where(connections.c.id==r['id']).values(expires=ts()-1))
            self.assertEqual(self.client.get(route+'/status',headers=self.ah).json()['state'],'expired')
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Expired'}).status_code,409)
            # Log in a fresh web session (`sh`) and start a third connection bound specifically to `sh`.
            session=self.client.post('/api/login',json={'email':'owner@example.com','password':self.pw}).json();sh=self.headers(session)
            r=self.client.post('/api/connect/start',headers=sh).json();route='/api/connect/'+r['id']
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':r['ticket'],'challenge':s256(v),'label':'Logout test'}).status_code,200)
            # Even the same user's OTHER web session (`self.ah`) cannot approve a connection started by `sh` (404); `sh` itself succeeds (200).
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=sh).status_code,200)
            # Logging out `sh` invalidates the pending token exchange so /exchange returns 403 Forbidden.
            self.client.post('/api/logout',headers=sh,json={})
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,403)

    # Verify /api/connect/installer validates server URLs, returns a valid portable setup zip without tokens, and completes end-to-end pairing.
    def test_12_portable_installer_download(self):
        # Import io/zipfile to inspect the returned zip bytes in memory, plus secrets and s256 for PKCE exchange.
        import io,zipfile,secrets
        from connection_flow import s256
        # Clear rate-limit state for the portable installer download + pairing test.
        with patch('function._attempts',{}):
            # Confirm unauthenticated download (401) and untrusted external server URL ('http://evil.test' -> 400) are rejected.
            path='/api/connect/installer';body={'server':'http://localhost:8000'}
            self.assertEqual(self.client.post(path,json=body).status_code,401)
            self.assertEqual(self.client.post(path,headers=self.ah,json={'server':'http://evil.test'}).status_code,400)
            # Download the portable installer zip for http://localhost:8000 as the authenticated owner.
            result=self.client.post(path,headers=self.ah,json=body);self.assertEqual(result.status_code,200,result.text[:100] if result.status_code!=200 else '')
            # Open the downloaded zip in memory and verify connection.json (no secret token), Start-Connect.cmd, and portable_worker.py are present.
            with zipfile.ZipFile(io.BytesIO(result.content)) as z:
                data=json.loads(z.read('connection.json'));self.assertIn('Start-Connect.cmd',z.namelist());self.assertIn('runtime/portable_worker.py',z.namelist());self.assertNotIn('token',data)
            # Verify the response header matches connection.json's id, then claim, reject cross-org approval, approve as owner, exchange for a device token, verify /api/me, and log out.
            self.assertEqual(result.headers['x-ai-receipt-connection'],data['id']);route='/api/connect/'+data['id'];verifier=secrets.token_urlsafe(32)
            self.assertEqual(self.client.post(route+'/claim',json={'ticket':data['ticket'],'challenge':s256(verifier),'label':'Portable'}).status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh).status_code,404)
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah).status_code,200)
            exchanged=self.client.post(route+'/exchange',json={'verifier':verifier});self.assertEqual(exchanged.status_code,200);dh=self.headers(exchanged.json());self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device');self.client.post('/api/logout',headers=dh,json={})

    # Verify desktop app connection setup: browser_proof verification, non-interference across concurrent setups, atomic exchange, and trace ingestion.
    def test_13_desktop_connection_reusable(self):
        # Import secrets for high-entropy PKCE verifiers and s256 for computing SHA-256 challenges.
        import secrets
        from connection_flow import s256
        # Reset in-memory rate-limit counters before testing desktop onboarding.
        with patch('function._attempts',{}):
            # Generate a 48-byte PKCE verifier and initiate an unauthenticated desktop setup request.
            v=secrets.token_urlsafe(48)
            r=self.client.post('/api/desktop/start',json={'challenge':s256(v),'label':'Desktop test'})
            self.assertEqual(r.status_code,200,r.text)
            # Extract desktop request ID and browser_proof required to authorize reviewing/approving in the web UI.
            d=r.json();route='/api/desktop/'+d['id'];proof={'proof':d['browser_proof']}
            # Confirm /desktop/start never returns a bearer token upfront.
            self.assertNotIn('token',d)
            # Reviewing requires authentication (401) and a valid browser_proof (403 on wrong proof).
            self.assertEqual(self.client.post(route+'/review',json=proof).status_code,401)
            self.assertEqual(self.client.post(route+'/review',headers=self.ah,json={'proof':secrets.token_urlsafe(32)}).status_code,403)
            # Valid review returns the 8-char verification prefix matching s256(v)[:8].
            self.assertEqual(self.client.post(route+'/review',headers=self.ah,json=proof).json()['verification'],s256(v)[:8])
            # Exchange before approval reports state='pending_approval'.
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).json()['state'],'pending_approval')
            # Independent setup request never cancels the first request.
            # Starting a second desktop setup request must succeed without invalidating the first pending request.
            another=self.client.post('/api/desktop/start',json={'challenge':s256(secrets.token_urlsafe(48)),'label':'Another setup'})
            self.assertEqual(another.status_code,200)
            # Member approves the first desktop request (200); another org attempting to approve after gets 409 Conflict.
            self.assertEqual(self.client.post(route+'/approve',headers=self.mh,json=proof).status_code,200)
            self.assertEqual(self.client.post(route+'/approve',headers=self.oh,json=proof).status_code,409)
            # Exchanging with a wrong verifier is rejected with 403 Forbidden.
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':secrets.token_urlsafe(48)}).status_code,403)
            # Launch two concurrent /exchange calls to verify single-use locking (exactly one 200 and one 409).
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                responses=list(pool.map(lambda _:self.client.post(route+'/exchange',json={'verifier':v}),range(2)))
            self.assertEqual(sorted(r.status_code for r in responses),[200,409])
            # Extract the issued device token and verify it belongs to self.member as session_kind='device'.
            issued=next(r.json() for r in responses if r.status_code==200);dh=self.headers(issued)
            self.assertEqual(issued['user']['id'],self.member['user']['id'])
            self.assertEqual(self.client.get('/api/me',headers=dh).json()['session_kind'],'device')
            # Confirm the desktop device token can push traces to /v1/traces, then log out cleanly.
            self.assertEqual(self.client.post('/v1/traces',headers=dh,json={'resourceSpans':[]}).status_code,200)
            self.client.post('/api/logout',headers=dh,json={})

    # Verify desktop connection request expiry (410 Gone), explicit decline (409), and approval invalidation after web logout (403).
    def test_14_desktop_expiry_decline_and_logout(self):
        # Import secrets, PKCE helper, desktop_requests table, timestamp helper, and SQLAlchemy update.
        import secrets
        from connection_flow import s256
        from store import desktop_requests,ts
        from sqlalchemy import update
        # Clear rate-limit counters so multiple /desktop/start calls execute cleanly.
        with patch('function._attempts',{}):
            # Helper to start a fresh desktop request and return (verifier, response_json, base_route, proof_payload).
            def start():
                # Generate verifier, call /api/desktop/start, and build route + proof dicts.
                v=secrets.token_urlsafe(48);d=self.client.post('/api/desktop/start',json={'challenge':s256(v),'label':'Test'}).json()
                return v,d,'/api/desktop/'+d['id'],{'proof':d['browser_proof']}
            # Scenario 1: Backdate expires in DB and verify both /approve and /exchange return 410 Gone.
            v,d,route,proof=start()
            with engine.begin() as c:c.execute(update(desktop_requests).where(desktop_requests.c.id==d['id']).values(expires=ts()-1))
            self.assertEqual(self.client.post(route+'/approve',headers=self.ah,json=proof).status_code,410)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,410)
            # Scenario 2: Declining a desktop request returns 200 and causes subsequent /exchange to fail with 409 Conflict.
            v,d,route,proof=start()
            self.assertEqual(self.client.post(route+'/decline',headers=self.ah,json=proof).status_code,200)
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,409)
            # Scenario 3: Approve with a web session (`sh`), then log out `sh`, and verify /exchange is denied with 403 Forbidden.
            v,d,route,proof=start()
            sh=self.headers(self.client.post('/api/login',json={'email':'owner@example.com','password':self.pw}).json())
            self.assertEqual(self.client.post(route+'/approve',headers=sh,json=proof).status_code,200)
            self.client.post('/api/logout',headers=sh,json={})
            self.assertEqual(self.client.post(route+'/exchange',json={'verifier':v}).status_code,403)

    # Verify changing preferred display currency (INR -> USD) preserves the configured monthly budget amount and original budget_currency.
    def test_14b_currency_switch_preserves_budget(self):
        # Patch get_fx to a fixed INR/USD rate of 92.51 so budget_usd conversion is deterministic.
        with patch('function.get_fx',return_value={'rate':92.51,'date':'2026-12-10'}):
            # Set preferred_currency=INR, budget_currency=INR, and monthly_budget='20'.
            r=self.client.put('/api/settings',headers=self.oh,json={'preferred_currency':'INR','budget_currency':'INR','monthly_budget':'20'})
            self.assertEqual(r.status_code,200,r.text)
            # Switch display preferred_currency to USD without overwriting monthly_budget or budget_currency.
            r=self.client.put('/api/settings',headers=self.oh,json={'preferred_currency':'USD'})
            self.assertEqual(r.status_code,200,r.text)
            # Confirm monthly_budget remains '20' in INR while preferred_currency switched to USD and budget_usd equals 20 / 92.51.
            self.assertEqual(r.json()['monthly_budget'],'20')
            self.assertEqual(r.json()['budget_currency'],'INR')
            self.assertEqual(r.json()['preferred_currency'],'USD')
            self.assertAlmostEqual(r.json()['budget_usd'],20/92.51)
            # Reset monthly_budget back to None so later tests are unaffected.
            self.client.put('/api/settings',headers=self.oh,json={'monthly_budget':None})

    # Verify /api/desktop/download-status accurately reflects whether AIReceipt-Setup.exe is built on disk and returns 503 if absent.
    def test_15_installer_status_no_fake_download(self):
        # Import Path locally and check whether the Windows installer executable exists under backend/downloads/.
        from pathlib import Path
        exists=(ROOT/'backend/downloads/AIReceipt-Setup.exe').is_file()
        # Confirm /api/desktop/download-status reports windows=exists truthfully.
        self.assertEqual(self.client.get('/api/desktop/download-status').json()['windows'],exists)
        # If the Windows installer binary is not present, downloading /api/desktop/windows.exe must return 503 rather than a fake file.
        if not exists:self.assertEqual(self.client.get('/api/desktop/windows.exe').status_code,503)


# Integration test suite verifying multi-role permissions, hierarchical visibility scoping, member reassignment, and ownership transfer.
class RoleTests(unittest.TestCase):
    # Exercise owner, admin, finance_manager, finance, department_head, team_lead, and member permissions in one isolated org.
    def test_scope_and_transfer(self):
        # Import SQLAlchemy insert and store helpers to seed one synthetic inference event per user role.
        from sqlalchemy import insert
        from store import uid,ts
        # Run within a fresh TestClient lifespan context with rate-limit attempts cleared.
        with TestClient(app) as client,patch('function._attempts',{}):
            # Shared password for all synthetic users in this role test organization.
            password="role-test-only-4321"
            # Helper to issue an API request with optional Bearer token, assert expected HTTP status, and return parsed JSON.
            def call(method,path,account=None,body=None,status=200):
                # Attach Authorization header when an account dict is supplied.
                headers={"Authorization":"Bearer "+account["token"]} if account else {}
                r=client.request(method,"/api/"+path,json=body,headers=headers)
                self.assertEqual(r.status_code,status,(path,r.text[:140]))
                return r.json()
            # Helper to log in a user as either a 'web' or 'device' session.
            def login(email,kind="web"):
                return call("POST","login",body=dict(email=email,password=password,kind=kind))
            # Register a brand-new organization 'Roles' and confirm the creator receives role='owner'.
            owner=call("POST","register",body=dict(email="creator@roles.test",name="Creator",organisation="Roles",password=password))
            self.assertEqual(owner["user"]["role"],"owner")
            # Helper to invite, register, and optionally promote a user to a target role/extra_roles (verifying old session invalidation on role change).
            def add(name,dept,team,role,extra=None):
                # Build synthetic email and department/team placement.
                email=name+"@roles.test"
                fields=dict(department=dept,team=team)
                # Owner invites the user and registers them via the invite code.
                invite=call("POST","invitations",owner,dict(email=email,**fields))
                user=call("POST","register",body=dict(email=email,name=name,password=password,invite=invite["invite"]))
                # When assigning a non-member role, PATCH the member, confirm their pre-promotion token is revoked (401), and re-login.
                if role!="member":
                    call("PATCH","members/"+user["user"]["id"],owner,dict(**fields,role=role,extra_roles=extra or []))
                    call("GET","me",user,status=401)
                    user=login(email)
                return user
            # Provision six users across Dev (Blue/Green) and Sales (Blue/Red) covering all RBAC roles.
            lead=add("lead","Dev","Blue","team_lead")
            head=add("head","Dev","Green","department_head")
            employee=add("person","Dev","Blue","member")
            fin=add("finance","Sales","Blue","finance",["team_lead"])
            mgr=add("manager","Sales","Red","finance_manager")
            admin=add("second","Sales","Red","admin")
            # Helper returning the /members/{id} relative API path for an account.
            def path(a):return "members/"+a["user"]["id"]
            # Insert 1 inference event with private details for each of the 6 users so call visibility counts can be verified per role.
            with engine.begin() as c:
                for a in [lead,head,employee,fin,mgr,admin]:
                    u=a["user"]
                    c.execute(insert(events).values(id=uid(),org_id=u["org_id"],user_id=u["id"],at=ts(),source="test",kind="inference",dept=u["department"],team=u["team"],member=u["name"],failed=False,details={"private":"test"}))
            # Check /dashboard and /carbon call counts per role: team_lead=2 (Dev/Blue), dept_head=3 (Dev), member=1 (self), finance/mgr/admin/owner=6 (all org); ensure other users' private details are stripped.
            for a,count in [(lead,2),(head,3),(employee,1),(fin,6),(mgr,6),(admin,6),(owner,6)]:
                for endpoint in ("dashboard","carbon"):
                    result=call("GET",endpoint,a)
                    self.assertEqual(result["summary"]["calls"],count)
                    if endpoint=="dashboard":
                        self.assertTrue(all(not row["details"] for row in result["events"] if row["user_id"]!=a["user"]["id"]))
            # Confirm Dev team_lead sees 0 calls when filtering by Sales department.
            self.assertEqual(call("GET","dashboard?dept=Sales",lead)["summary"]["calls"],0)
            # Confirm finance+team_lead sees only their 1 team member in /members, whereas Dev dept_head sees all 3 Dev members.
            self.assertEqual(len(call("GET","members",fin)),1)
            self.assertEqual(len(call("GET","members",head)),3)
            # Confirm member, team_lead, department_head, and read-only finance cannot read or modify /settings (403).
            for a in (employee,lead,head,fin):
                call("GET","settings",a,status=403)
                call("PUT","settings",a,{"monthly_budget":10},403)
            # Confirm finance user can still pair a personal device, while that device token cannot access /dashboard (403).
            call("POST","devices/pair-code",fin)
            device=login("finance@roles.test","device")
            call("GET","dashboard",device,status=403)
            # Confirm finance_manager can update financial budget/currency settings, cannot toggle privacy setting cross_user_repetition (403), and does not see it in GET /settings.
            call("PUT","settings",mgr,{"monthly_budget":25,"preferred_currency":"USD"})
            call("PUT","settings",mgr,{"cross_user_repetition":True},403)
            self.assertNotIn("cross_user_repetition",call("GET","settings",mgr))
            # Confirm team_lead can invite into their own Dev/Blue team, while finance (who only has team_lead in Sales/Blue) cannot invite into Dev/Blue (403).
            fields=dict(department="Dev",team="Blue")
            call("POST","invitations",lead,dict(email="ok@roles.test",**fields))
            call("POST","invitations",fin,dict(email="no@roles.test",**fields),403)
            # Confirm privilege escalation guards: dept_head cannot promote to admin (403), admin cannot grant extra admin (403), owner cannot grant extra owner (422), admin cannot deactivate owner (403).
            call("PATCH",path(employee),head,dict(**fields,role="admin"),403)
            call("PATCH",path(employee),admin,dict(**fields,extra_roles=["admin"]),403)
            call("PATCH",path(employee),owner,dict(**fields,extra_roles=["owner"]),422)
            call("PATCH",path(owner),admin,dict(**fields,active=False),403)
            # Confirm dept_head can reassign employee from Dev/Blue to Dev/Green, and that doing so invalidates employee's old session token (401).
            call("PATCH",path(employee),head,dict(department="Dev",team="Green"))
            call("GET","me",employee,status=401)
            # Confirm ownership transfer requires the owner's password (wrong password -> 403, correct password -> 200), revokes both old sessions (401), and promotes admin to role='owner'.
            call("POST","ownership/"+admin["user"]["id"],owner,{"password":"wrong"},403)
            call("POST","ownership/"+admin["user"]["id"],owner,{"password":password})
            for a in (owner,admin):call("GET","me",a,status=401)
            self.assertEqual(login("second@roles.test")["user"]["role"],"owner")
# Allow running this hosted integration test file directly via `python test_hosted_app.py`.
if __name__=='__main__': unittest.main()

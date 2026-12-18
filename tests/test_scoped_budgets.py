# ==============================================================================
# File: tests/test_scoped_budgets.py
# Purpose: Integration tests for department-level and team-level monthly
#          monetary budgets and token allowances using FastAPI's TestClient.
# Responsibilities:
#   - Set up an in-memory SQLite database seeded with two organisations, multiple
#     departments/teams, and sample inference usage events.
#   - Verify department and team budget allocation, remaining balance math, and
#     token-only allocation/removal behavior.
#   - Verify currency conversion, partial pricing flags, role-based access
#     control (RBAC), tenant isolation, and input validation.
# ==============================================================================
"""Monthly department/team allocations with actual HTTP and filtered dashboard tests."""
# sys lets us add the backend/ directory to Python's module search path.
import sys
# unittest provides the test runner, TestCase base class, and assertions.
import unittest
# datetime and timezone let us construct deterministic UTC month boundaries.
from datetime import datetime, timezone
# Path resolves the backend directory relative to this test file.
from pathlib import Path
# patch replaces database engine, settings, and clock helpers during tests.
from unittest.mock import patch

# Prepend backend/ to sys.path so backend modules import cleanly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
# TestClient drives FastAPI routes synchronously over HTTP without a live socket.
from fastapi.testclient import TestClient
# SQLAlchemy helpers to create an in-memory DB, insert rows, and inspect tables.
from sqlalchemy import create_engine, insert, select
# StaticPool keeps the single SQLite in-memory database alive across connections.
from sqlalchemy.pool import StaticPool
# function holds backend dependencies (engine, auth, settings, clock helpers).
import function as fn
# main exposes the FastAPI application under test.
import main
# Import table definitions for seeding orgs, users, events, and checking budgets.
from store import metadata, orgs, users, events, scoped_budgets


# Test suite verifying scoped department/team budget allocation and reporting.
class ScopedBudgetTests(unittest.TestCase):
    # Initialize a fresh in-memory database, seed fixture data, and wire TestClient.
    def setUp(self):
        # Create a thread-safe in-memory SQLite engine shared across TestClient requests.
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        # Create all backend tables in the fresh in-memory database.
        metadata.create_all(self.engine)
        # Default authenticated user identity representing the owner of org 'o'.
        self.owner = dict(id='owner', org_id='o', organisation='A', department='Engineering', team='Core', role='owner', session_kind='web')
        # Active user returned by the mocked auth dependency; tests mutate this to test RBAC.
        self.user = self.owner
        # Fixed UTC timestamp for the start of December 2026.
        self.start = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
        # Baseline org settings with INR currency, 1000 INR org budget, and 100 INR/USD rate.
        self.conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='1000', monthly_token_allowance=None,
                         fx={'rate': 100, 'date': '2026-12-01'}, usd_to_inr=100, budget_usd=10, cross_user_repetition=False, rates={})
        # Seed organisations, users across departments/teams, and sample inference events.
        with self.engine.begin() as c:
            # Insert two separate organisations ('o' and 'other') to test tenant isolation.
            c.execute(insert(orgs), [dict(id='o', name='A', config={}), dict(id='other', name='B', config={})])
            # Define four users across Engineering (Core, Ops), Finance (Core), and org 'other'.
            rows = [('owner','o','Engineering','Core','owner'), ('eng2','o','Engineering','Ops','member'),
                    ('fin','o','Finance','Core','member'), ('alien','other','Secret','Core','owner')]
            # Insert all four user records into the users table.
            c.execute(insert(users), [dict(id=i,org_id=o,email=f'{i}@example.test',name=i,department=d,team=t,role=r,password='fixture',active=True) for i,o,d,t,r in rows])
            # Insert one inference event per user (120 tokens each; costs $1, $2, $1, and None).
            c.execute(insert(events), [dict(id='e'+i,org_id=o,user_id=i,at=self.start+100,source='test',kind='inference',model='test',input_tokens=100,output_tokens=20,failed=False,estimated_usd=cost,dept=d,team=t,member=i,details={})
                                        for (i,o,d,t,_),cost in zip(rows,[1,2,1,None])])
        # Patch backend engine, settings loader, month_start, and current timestamp for determinism.
        self.patches = [patch.object(fn,'engine',self.engine),patch.object(fn,'settings',side_effect=lambda *a,**kw: self.conf.copy()),
                        patch.object(fn,'month_start',return_value=self.start),patch.object(fn,'ts',return_value=self.start+86400)]
        # Activate every patch before creating the TestClient.
        for p in self.patches: p.start()
        # Keep the actual web_user and budget_manager dependency chain, replacing only authentication.
        main.app.dependency_overrides[fn.auth] = lambda: self.user
        # Instantiate the FastAPI TestClient for issuing HTTP calls to the app.
        self.client = TestClient(main.app)

    # Clean up TestClient, FastAPI dependency overrides, patches, and DB engine after each test.
    def tearDown(self):
        # Close the TestClient HTTP session.
        self.client.close()
        # Remove the auth dependency override so it does not leak to other test suites.
        main.app.dependency_overrides.pop(fn.auth,None)
        # Stop all active mocks in reverse order.
        for p in reversed(self.patches): p.stop()
        # Dispose the SQLAlchemy engine and release the in-memory database.
        self.engine.dispose()

    # Helper to PUT a scoped budget or token allocation for a department or team.
    def allocate(self, dept='Engineering', team='', budget='600', tokens=None, currency='INR'):
        # Send the scoped budget configuration payload to /api/settings/scoped-budgets.
        return self.client.put('/api/settings/scoped-budgets', json=dict(department=dept,team=team,monthly_budget=budget,monthly_token_allowance=tokens,budget_currency=currency))

    # Helper to GET /api/dashboard with optional scope filters and return its summary block.
    def report(self, **filters):
        # Query the dashboard endpoint with department/team/member filters.
        r = self.client.get('/api/dashboard',params=filters)
        # Ensure the dashboard call succeeded with HTTP 200.
        self.assertEqual(r.status_code,200,r.text)
        # Return only the summary section where budget and usage_balance fields live.
        return r.json()['summary']

    # Verify department-level and team-level budgets compute remaining amounts independently of org budget.
    def test_department_and_team_totals(self):
        # Allocate 600 INR to Engineering department (spend is $1+$2 = 300 INR).
        self.assertEqual(self.allocate().status_code,200)
        # Allocate 200 INR specifically to Engineering -> Core team (spend is $1 = 100 INR).
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        # Fetch the dashboard summary filtered to Engineering department.
        a = self.report(dept='Engineering')
        # Confirm the active budget scope label is 'Engineering'.
        self.assertEqual(a['budget_scope'],'Engineering')
        # Confirm 600 - 300 = 300 INR remains for Engineering.
        self.assertEqual(a['remaining_budget'],300)
        # Confirm remaining percentage is 300 / 600 = 50%.
        self.assertEqual(a['usage_balance']['remaining_percentage'],50)
        # Confirm Engineering had 2 calls (owner + eng2).
        self.assertEqual(a['calls'],2)
        # Fetch the dashboard summary filtered to Engineering -> Core team.
        b = self.report(dept='Engineering',team='Core')
        # Confirm 200 - 100 = 100 INR remains for Engineering/Core.
        self.assertEqual(b['remaining_budget'],100)
        # Confirm Engineering/Core had 1 call (owner).
        self.assertEqual(b['calls'],1)
        # Confirm unfiltered org summary still shows 1000 - 400 = 600 INR remaining.
        self.assertEqual(self.report()['remaining_budget'],600) # existing organisation budget unchanged
        # Finance has no scoped budget, so budget_configured must be False.
        self.assertFalse(self.report(dept='Finance')['budget_configured'])
        # Filtering by team='Core' without department is ambiguous because Finance also has a Core team.
        self.assertFalse(self.report(team='Core')['budget_configured']) # shared team name, ambiguous department
        # Filtering down to an individual member does not inherit a scoped budget.
        self.assertFalse(self.report(dept='Engineering',member='owner')['budget_configured'])

    # Verify token-only scoped allocations work and clearing them reverts to usage_only mode.
    def test_token_only_and_remove(self):
        # Allocate a 1000-token allowance (no monetary budget) to Engineering.
        self.assertEqual(self.allocate(budget=None,tokens=1000).status_code,200)
        # Fetch Engineering's dashboard summary.
        a = self.report(dept='Engineering')
        # Confirm usage_balance reports token_allocation mode.
        self.assertEqual(a['usage_balance']['mode'],'token_allocation')
        # Engineering used 2 * 120 = 240 tokens, leaving 1000 - 240 = 760 tokens remaining.
        self.assertEqual(a['usage_balance']['tokens_remaining'],760)
        # Remove both monetary budget and token allowance for Engineering.
        self.assertEqual(self.allocate(budget=None,tokens=None).status_code,200)
        # Confirm Engineering falls back to usage_only mode after removal.
        self.assertEqual(self.report(dept='Engineering')['usage_balance']['mode'],'usage_only')

    # Verify USD-denominated scoped budgets convert properly and missing event prices flag partial data.
    def test_currency_and_partial_pricing(self):
        # Allocate a $6 USD budget to Engineering while preferred_currency is INR.
        self.assertEqual(self.allocate(budget='6',currency='USD').status_code,200)
        # At 100 INR/USD, $6 - $3 = $3 = 300 INR remaining.
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],300)
        # Switch the user/org display currency preference to USD.
        self.conf['preferred_currency']='USD'
        # Confirm remaining budget is now reported directly as $3 USD.
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],3)
        # Clear FX rate to confirm USD-budget vs USD-preferred needs no FX rate.
        self.conf['fx']=None
        # Remaining budget should still be $3 USD even without FX metadata.
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],3)
        # Import update here to remove the price from one Engineering event.
        from sqlalchemy import update
        # Set eng2's event estimated_usd to NULL to simulate an unpriced call.
        with self.engine.begin() as c: c.execute(update(events).where(events.c.id=='eeng2').values(estimated_usd=None))
        # Re-query Engineering's summary with partial pricing data.
        a=self.report(dept='Engineering')
        # Confirm pricing_complete is now False.
        self.assertFalse(a['pricing_complete'])
        # Confirm usage_balance also flags partial=True.
        self.assertTrue(a['usage_balance']['partial'])
        # Only owner's $1 call is priced, so remaining shows $6 - $1 = $5.
        self.assertEqual(a['remaining_budget'],5)

    # Verify role-based access control (RBAC) for budget edits/views and cross-org isolation.
    def test_rbac_and_tenant_isolation(self):
        # Owner allocates Engineering department budget (600 INR).
        self.assertEqual(self.allocate().status_code,200)
        # Owner allocates Engineering/Core team budget (200 INR).
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        # Allocating for 'Secret' (which belongs to org 'other') must return 404 Not Found.
        self.assertEqual(self.allocate(dept='Secret').status_code,404)
        # Switch active user role to read-only 'finance'.
        self.user=dict(self.owner,role='finance')
        # 'finance' role cannot modify scoped budgets (403 Forbidden).
        self.assertEqual(self.allocate().status_code,403)
        # 'finance' role cannot access the scoped-budgets settings endpoint (403 Forbidden).
        self.assertEqual(self.client.get('/api/settings/scoped-budgets').status_code,403)
        # 'finance' role can still view Engineering's remaining budget on the dashboard.
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],300)
        # Switch active user role to 'department_head' (scoped to Engineering).
        self.user=dict(self.owner,role='department_head')
        # Default dashboard view automatically scopes to the department_head's Engineering dept.
        self.assertEqual(self.report()['budget_scope'],'Engineering')
        # Department head sees Engineering's 300 INR remaining budget.
        self.assertEqual(self.report()['remaining_budget'],300)
        # Department head cannot view Finance's budget configuration.
        self.assertFalse(self.report(dept='Finance')['budget_configured'])
        # Switch active user role to 'team_lead' (scoped to Engineering/Core).
        self.user=dict(self.owner,role='team_lead')
        # Team lead sees their own Core team's 100 INR remaining budget.
        self.assertEqual(self.report()['remaining_budget'],100)
        # Team lead cannot view Ops team's budget configuration.
        self.assertFalse(self.report(team='Ops')['budget_configured'])
        # Switch active user role to regular 'member'.
        self.user=dict(self.owner,role='member')
        # Regular members do not see department budget configuration.
        self.assertFalse(self.report(dept='Engineering')['budget_configured'])
        # Switch active user role to 'finance_manager' (allowed to manage budgets).
        self.user=dict(self.owner,role='finance_manager')
        # Finance manager successfully allocates 100 INR to Finance department.
        self.assertEqual(self.allocate(dept='Finance',budget='100').status_code,200)
        # Switch active user to 'alien' in organisation 'other'.
        self.user=dict(self.owner,id='alien',org_id='other',department='Secret')
        # Fetch scoped-budgets settings for org 'other'.
        result=self.client.get('/api/settings/scoped-budgets').json()
        # Confirm org 'other' only sees its own department ('Secret').
        self.assertEqual(result['departments'],['Secret'])
        # Confirm org 'other' sees no allocations from org 'o'.
        self.assertEqual(result['allocations'],[])
        # Confirm org 'other' cannot view org 'o' Engineering budget via dashboard.
        self.assertFalse(self.report(dept='Engineering')['budget_configured'])
        # Confirm org 'other' gets 404 when trying to allocate to org 'o' Engineering.
        self.assertEqual(self.allocate().status_code,404)

    # Verify input validation errors and independent storage for same-named teams in different departments.
    def test_validation_and_same_named_teams(self):
        # Negative monthly budget must fail request validation with 422 Unprocessable Entity.
        self.assertEqual(self.allocate(budget='-1').status_code,422)
        # Fractional token allowance must fail integer validation with 422.
        self.assertEqual(self.allocate(tokens=2.5).status_code,422)
        # Unknown team name within Engineering must return 404 Not Found.
        self.assertEqual(self.allocate(team='Unknown').status_code,404)
        # Allocate 200 INR to Engineering -> Core.
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        # Allocate 300 INR to Finance -> Core (same team name, different department).
        self.assertEqual(self.allocate(dept='Finance',team='Core',budget='300').status_code,200)
        # Update Engineering -> Core budget to 250 INR (upsert rather than duplicate).
        self.assertEqual(self.allocate(team='Core',budget='250').status_code,200)
        # Verify Engineering -> Core remaining is 250 - 100 = 150 INR.
        self.assertEqual(self.report(dept='Engineering',team='Core')['remaining_budget'],150)
        # Verify Finance -> Core remaining is 300 - 100 = 200 INR (untouched by Engineering update).
        self.assertEqual(self.report(dept='Finance',team='Core')['remaining_budget'],200)
        # Inspect the underlying scoped_budgets table directly to verify row count.
        with self.engine.connect() as c:
            # Confirm exactly 2 allocation rows exist (Engineering/Core and Finance/Core).
            self.assertEqual(len(c.execute(select(scoped_budgets)).all()),2)

# Allow running this test suite directly via `python tests/test_scoped_budgets.py`.
if __name__ == '__main__': unittest.main()

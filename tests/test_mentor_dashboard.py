# ==============================================================================
# File: tests/test_mentor_dashboard.py
# Purpose: Isolated end-to-end tests for the mentor/management dashboard,
#          recommendation savings math, tenant/department/member scoping,
#          currency conversion, and 30-day carbon reporting.
# Responsibility: Populate a self-contained in-memory SQLite database with a
#                 30-day synthetic multi-user dataset and verify dashboard(),
#                 decide(), and carbon_report() outputs and invariants.
# ==============================================================================

"""Isolated reporting tests. Synthetic usage never enters a real organisation."""
# Import os for environment compatibility alongside sys/unittest for test runner setup and assertions.
import os
# Import sys to prepend the backend/ folder onto the module import search path.
import sys
# Import unittest to define and execute the MentorDashboardTests suite.
import unittest
# Import datetime, timezone, and timedelta to construct deterministic UTC timestamps for the 30-day test window.
from datetime import datetime, timezone, timedelta
# Import Path to resolve the repository root directory reliably across platforms.
from pathlib import Path
# Import patch to temporarily swap database engine, settings, and clock helpers in the backend app module.
from unittest.mock import patch

# Add backend/ to sys.path so we can import the FastAPI/application handlers and SQLAlchemy schema directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
# Import SQLAlchemy Core helpers used to spin up an in-memory SQLite engine and insert synthetic test records.
from sqlalchemy import create_engine, insert, select, update
# Import the main backend module containing dashboard(), decide(), and carbon_report().
import function as app
# Import execution module alongside app so backend execution helpers are initialized as in production.
import execution
# Import the SQLAlchemy metadata and core table definitions (orgs, users, events, findings).
from store import metadata, orgs, users, events, findings
# Import recommendation_totals helper referenced by dashboard savings aggregation.
from dashboard_savings import recommendation_totals


# Test suite verifying dashboard aggregation, tenant isolation, savings deduplication, currency conversion, and carbon trends.
class MentorDashboardTests(unittest.TestCase):
    # Build an in-memory SQLite database with 2 orgs, 50 org users + 1 alien user, 1500 events, and 8 findings.
    def setUp(self):
        # Create an isolated in-memory SQLite database so no persistent project database is touched.
        self.engine = create_engine('sqlite:///:memory:')
        # Create all backend tables defined on store.metadata in the in-memory SQLite database.
        metadata.create_all(self.engine)
        # Anchor the synthetic reporting month at 2026-11-01 00:00:00 UTC.
        self.start = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
        # Set the end of the 30-day window exactly 30 * 86400 seconds after self.start.
        self.end = self.start + 30 * 86400
        # Configure INR reporting preferences, a 10000 INR budget, and an explicit USD-to-INR rate of 90.0.
        self.conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='10000', monthly_token_allowance=None, fx={'rate': 90.0, 'date': '2026-11-30'}, usd_to_inr=90., budget_usd=10000/90., cross_user_repetition=False, rates={})
        # Define the test organization's owner user record passed into authenticated endpoint functions.
        self.admin = dict(id='u0', org_id='o', name='Demo owner', department='Engineering', team='A', role='owner', organisation='TEST ONLY')
        # Open a transaction on the in-memory database to seed synthetic orgs, users, events, and findings.
        with self.engine.begin() as c:
            # Insert the primary test organization 'o' and an unrelated tenant 'other' to test tenant isolation.
            c.execute(insert(orgs), [dict(id='o',name='TEST ONLY',config={}),dict(id='other',name='Unrelated tenant',config={})])
            # Define the three departments cycled across the 50 synthetic members (17 Engineering, 17 Finance, 16 Research).
            departments = ['Engineering','Finance','Research']
            # Generate 50 synthetic users (u0 is owner, u1..u49 are members) across the three departments.
            people=[dict(id=f'u{i}',org_id='o',name=f'Test member {i}',email=f'test{i}@example.test',department=departments[i%3],team='A',role='owner' if i==0 else 'member',password='fixture-only',active=True) for i in range(50)]
            # Append an external tenant user whose massive spend must never leak into org 'o' reports.
            people.append(dict(id='alien',org_id='other',name='Other',email='other@example.test',department='Other',team='A',role='owner',password='fixture-only',active=True))
            # Bulk-insert all 51 synthetic users into the users table.
            c.execute(insert(users),people)
            # Prepare a list to accumulate 30 days * 50 users = 1500 inference events plus 1 unrelated-tenant event.
            rows=[]
            # Loop over 30 consecutive days in November 2026.
            for day in range(30):
                # Loop over all 50 users in org 'o' to create 1 inference event per user per day.
                for i in range(50):
                    # Append an event; user u49 has None USD cost (30 unpriced calls), and day 20 doubles co2_g to create a clear peak.
                    rows.append(dict(id=f'e{day}-{i}',org_id='o',user_id=f'u{i}',at=self.start+day*86400+3600+i,source='copilot-otel',kind='inference',model='fixture-a' if i%2 else 'fixture-b',input_tokens=100+i,output_tokens=20,failed=False,estimated_usd=None if i==49 else .001*(i+1),co2_g=.01*(i+1) if day!=20 else .02*(i+1),energy_kwh=.00001*(i+1),dept=departments[i%3],team='A',member=f'Test member {i}',details={}))
            # Add one high-cost event belonging to org 'other' to verify cross-tenant queries exclude it.
            rows.append(dict(rows[0],id='unrelated',org_id='other',user_id='alien',estimated_usd=99999))
            # Bulk-insert all 1501 telemetry events into the events table.
            c.execute(insert(events),rows)
            # Insert 8 findings covering shared review_id deduplication, semantic/unpriced/negative/rejected edge cases, and another user's finding.
            for id, status, value, review, kind, owner in [
                ('a','offered',.01,'first','prompt_compression','u0'),
                ('b','offered',.02,'first','model_switch','u0'),
                ('c','offered',.03,'second','prompt_compression','u0'),
                ('d','offered',.04,'manual','semantic_candidate','u0'),
                ('e','offered',None,'unknown','exact_repetition','u0'),
                ('f','offered',-.02,'negative','model_switch','u0'),
                ('g','rejected',.90,'rejected','prompt_compression','u0'),
                ('h','offered',.50,'other-member','prompt_compression','u1'),
            ]:
                # Build comparison JSON unless value is None (to simulate an unpriced offer 'e').
                comp=None if value is None else dict(review_id=review,potential_usd_saved=value,before=dict(model='fixture-a',input=10,usd=.5),after=dict(model='fixture-b',input=1,usd=.5-value))
                # Insert each synthetic finding row into the findings table.
                c.execute(insert(findings).values(id=id,org_id='o',user_id=owner,at=self.start+100,kind=kind,reason='test-only',mode='advisory',comparison=comp,status=status,session='s'))

    # Dispose of the in-memory SQLite engine after each test finishes.
    def tearDown(self):
        # Close all pooled SQLite connections cleanly.
        self.engine.dispose()

    # Helper method invoking app.dashboard() with patched engine, settings, month_start, and ts clock.
    def dashboard(self, user=None, dept=None):
        # Patch app globals so dashboard() reads from our in-memory database and deterministic 30-day window.
        with patch.object(app,'engine',self.engine),patch.object(app,'settings',return_value=self.conf),patch.object(app,'month_start',return_value=self.start),patch.object(app,'ts',return_value=self.end):
            # Call dashboard() for the given department filter and user (defaulting to the org owner self.admin).
            return app.dashboard(dept,None,None,user or self.admin)

    # Verify total counts, partial pricing flags, group/event limits, model sums, and role/department scoping.
    def test_realistic_fixture_and_scope(self):
        # Fetch the full-org dashboard payload as the owner user.
        d=self.dashboard()
        # Confirm exactly 1500 org events are counted (excluding the 'other' tenant's 99999 USD event).
        self.assertEqual(d['summary']['calls'],1500)
        # Confirm 1470 calls have prices (50*30 minus user u49's 30 unpriced calls).
        self.assertEqual(d['summary']['priced_calls'],1470)
        # Confirm pricing_complete is False because 30 calls lack an estimated_usd value.
        self.assertFalse(d['summary']['pricing_complete'])
        # Confirm all 50 members appear in the grouped breakdown.
        self.assertEqual(len(d['groups']),50)
        # Confirm all 3 departments (Engineering, Finance, Research) are represented across groups.
        self.assertEqual(len({r['dept'] for r in d['groups']}),3)
        # Confirm the recent events feed is capped at 200 items.
        self.assertEqual(len(d['events']),200)
        # Confirm per-model call counts sum back to all 1500 calls.
        self.assertEqual(sum(r['calls'] for r in d['models']),1500)
        # Confirm per-model CO2 totals sum to the summary CO2 total.
        self.assertAlmostEqual(sum(r['co2_g'] for r in d['models']),d['summary']['co2_g'])
        # Confirm confirmed_savings remains 'not_verified' because no post-action baseline verification exists.
        self.assertEqual(d['confirmed_savings']['status'],'not_verified')
        # Confirm u0 sees only their 7 findings while u1's finding 'h' stays private.
        self.assertEqual(len(d['findings']),7) # other member's decisions stay private
        # Confirm filtering by Engineering includes 17 members * 30 days = 510 calls.
        self.assertEqual(self.dashboard(dept='Engineering')['summary']['calls'],510)
        # Demote a copy of admin to 'member' role to test personal-scope visibility.
        personal=dict(self.admin,role='member')
        # Confirm a member sees only their own 30 calls (1 per day * 30 days).
        self.assertEqual(self.dashboard(personal)['summary']['calls'],30)

    # Verify accept/reject decisions update savings without double counting or cross-user tampering.
    def test_accept_dismiss_and_no_double_counting(self):
        # Read initial optimization_performance metrics from the dashboard.
        d=self.dashboard()['optimization_performance']
        # Confirm available_savings is (max(0.01,0.02) + 0.03) * 90 = 4.5 INR (deduplicating review_id 'first').
        self.assertAlmostEqual(d['available_savings'],4.5)
        # Confirm estimated_savings is None before any recommendation is accepted.
        self.assertIsNone(d['estimated_savings'])
        # Confirm the 1 unpriced offer ('e') is tracked in unpriced_offers.
        self.assertEqual(d['unpriced_offers'],1)
        # Patch app.engine and exercise decision transitions for 'b' and unauthorized finding 'h'.
        with patch.object(app,'engine',self.engine):
            # Accepting finding 'b' (worth 0.02 USD) succeeds and updates 1 row.
            self.assertEqual(app.decide(app.Decision(ids=['b'],decision='accepted_manual'),self.admin)['updated'],1)
            # Re-accepting already-decided finding 'b' is idempotent and updates 0 rows (no double counting).
            self.assertEqual(app.decide(app.Decision(ids=['b'],decision='accepted_manual'),self.admin)['updated'],0)
            # Attempting to decide finding 'h' owned by u1 updates 0 rows (enforcing per-user ownership).
            self.assertEqual(app.decide(app.Decision(ids=['h'],decision='accepted_manual'),self.admin)['updated'],0)
        # Re-read optimization_performance after accepting 'b'.
        d=self.dashboard()['optimization_performance']
        # Confirm estimated_savings is now 0.02 * 90 = 1.8 INR.
        self.assertAlmostEqual(d['estimated_savings'],1.8)
        # Confirm remaining available_savings dropped to 0.03 * 90 = 2.7 INR (review_id 'first' resolved, 'second' still open).
        self.assertAlmostEqual(d['available_savings'],2.7)
        # Patch app.engine and reject the remaining actionable finding 'c'.
        with patch.object(app,'engine',self.engine):
            # Mark finding 'c' as rejected by the user.
            app.decide(app.Decision(ids=['c'],decision='rejected'),self.admin)
        # Fetch the updated dashboard after rejecting 'c'.
        d=self.dashboard()
        # Confirm available_savings becomes None when no positive priced actionable offers remain.
        self.assertIsNone(d['optimization_performance']['available_savings'])
        # Confirm estimated_savings remains 1.8 INR from accepted finding 'b'.
        self.assertAlmostEqual(d['optimization_performance']['estimated_savings'],1.8)
        # Confirm confirmed_savings stays 'not_verified' even after accepting recommendations.
        self.assertEqual(d['confirmed_savings']['status'],'not_verified')

    # Verify empty department filters, USD display mode, and missing FX-rate safety fallbacks.
    def test_empty_and_currency(self):
        # Query a nonexistent department to verify zero-data behavior.
        empty=self.dashboard(dept='Nonexistent')
        # Assert calls is 0 for an empty slice.
        self.assertEqual(empty['summary']['calls'],0)
        # Assert findings list is empty when filtered out (or scoped to no matches).
        self.assertEqual(empty['findings'],[])
        # Assert available_savings is None when no matching data exists.
        self.assertIsNone(empty['optimization_performance']['available_savings'])
        # Capture the baseline USD total before switching display currency.
        before=self.dashboard()['summary']['estimated_usd']
        # Switch preferred_currency to 'USD' in a fresh config dictionary.
        self.conf=dict(self.conf,preferred_currency='USD')
        # Re-query the dashboard under USD currency preference.
        d=self.dashboard()
        # Confirm estimated_cost matches estimated_usd directly without FX multiplication.
        self.assertAlmostEqual(d['summary']['estimated_cost'],before)
        # Confirm available_savings displays directly in USD (0.02 + 0.03 = 0.05).
        self.assertAlmostEqual(d['optimization_performance']['available_savings'],.05)
        # Set preferred_currency back to INR but remove both fx and usd_to_inr rates.
        self.conf=dict(self.conf,preferred_currency='INR',fx=None,usd_to_inr=None)
        # Confirm available_savings returns None instead of guessing a missing INR exchange rate.
        self.assertIsNone(self.dashboard()['optimization_performance']['available_savings'])

    # Verify the 30-day carbon report totals, daily trend points, model count, and peak day detection.
    def test_carbon_30_days(self):
        # Patch app globals so carbon_report() queries the in-memory database over the 30-day window.
        with patch.object(app,'engine',self.engine),patch.object(app,'settings',return_value=self.conf),patch.object(app,'month_start',return_value=self.start),patch.object(app,'ts',return_value=self.end):
            # Request the monthly carbon report as self.admin.
            d=app.carbon_report('monthly',None,None,None,self.admin)
        # Assert all 1500 org calls are included in the carbon summary.
        self.assertEqual(d['summary']['calls'],1500)
        # Assert the daily trend contains all 30 days.
        self.assertEqual(len(d['trend']),30)
        # Assert both synthetic models ('fixture-a' and 'fixture-b') appear in the model breakdown.
        self.assertEqual(len(d['models']),2)
        # Assert day 20 (2026-11-21), where we doubled co2_g, is identified as the highest-emissions date.
        self.assertEqual(max(d['trend'],key=lambda x:x['co2_g'])['date'],'2026-11-21')


# Allow executing this test file standalone via `python tests/test_mentor_dashboard.py`.
if __name__=='__main__':
    # Run the unittest test runner over MentorDashboardTests.
    unittest.main()

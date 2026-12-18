"""Isolated reporting tests. Synthetic usage never enters a real organisation."""
import os
import sys
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from sqlalchemy import create_engine, insert, select, update
import function as app
import execution
from store import metadata, orgs, users, events, findings
from dashboard_savings import recommendation_totals


class MentorDashboardTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        metadata.create_all(self.engine)
        self.start = datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp()
        self.end = self.start + 30 * 86400
        self.conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='10000', monthly_token_allowance=None, fx={'rate': 90.0, 'date': '2026-11-30'}, usd_to_inr=90., budget_usd=10000/90., cross_user_repetition=False, rates={})
        self.admin = dict(id='u0', org_id='o', name='Demo owner', department='Engineering', team='A', role='owner', organisation='TEST ONLY')
        with self.engine.begin() as c:
            c.execute(insert(orgs), [dict(id='o',name='TEST ONLY',config={}),dict(id='other',name='Unrelated tenant',config={})])
            departments = ['Engineering','Finance','Research']
            people=[dict(id=f'u{i}',org_id='o',name=f'Test member {i}',email=f'test{i}@example.test',department=departments[i%3],team='A',role='owner' if i==0 else 'member',password='fixture-only',active=True) for i in range(50)]
            people.append(dict(id='alien',org_id='other',name='Other',email='other@example.test',department='Other',team='A',role='owner',password='fixture-only',active=True))
            c.execute(insert(users),people)
            rows=[]
            for day in range(30):
                for i in range(50):
                    rows.append(dict(id=f'e{day}-{i}',org_id='o',user_id=f'u{i}',at=self.start+day*86400+3600+i,source='copilot-otel',kind='inference',model='fixture-a' if i%2 else 'fixture-b',input_tokens=100+i,output_tokens=20,failed=False,estimated_usd=None if i==49 else .001*(i+1),co2_g=.01*(i+1) if day!=20 else .02*(i+1),energy_kwh=.00001*(i+1),dept=departments[i%3],team='A',member=f'Test member {i}',details={}))
            rows.append(dict(rows[0],id='unrelated',org_id='other',user_id='alien',estimated_usd=99999))
            c.execute(insert(events),rows)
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
                comp=None if value is None else dict(review_id=review,potential_usd_saved=value,before=dict(model='fixture-a',input=10,usd=.5),after=dict(model='fixture-b',input=1,usd=.5-value))
                c.execute(insert(findings).values(id=id,org_id='o',user_id=owner,at=self.start+100,kind=kind,reason='test-only',mode='advisory',comparison=comp,status=status,session='s'))

    def tearDown(self):
        self.engine.dispose()

    def dashboard(self, user=None, dept=None):
        with patch.object(app,'engine',self.engine),patch.object(app,'settings',return_value=self.conf),patch.object(app,'month_start',return_value=self.start),patch.object(app,'ts',return_value=self.end):
            return app.dashboard(dept,None,None,user or self.admin)

    def test_realistic_fixture_and_scope(self):
        d=self.dashboard()
        self.assertEqual(d['summary']['calls'],1500)
        self.assertEqual(d['summary']['priced_calls'],1470)
        self.assertFalse(d['summary']['pricing_complete'])
        self.assertEqual(len(d['groups']),50)
        self.assertEqual(len({r['dept'] for r in d['groups']}),3)
        self.assertEqual(len(d['events']),200)
        self.assertEqual(sum(r['calls'] for r in d['models']),1500)
        self.assertAlmostEqual(sum(r['co2_g'] for r in d['models']),d['summary']['co2_g'])
        self.assertEqual(d['confirmed_savings']['status'],'not_verified')
        self.assertEqual(len(d['findings']),7) # other member's decisions stay private
        self.assertEqual(self.dashboard(dept='Engineering')['summary']['calls'],510)
        personal=dict(self.admin,role='member')
        self.assertEqual(self.dashboard(personal)['summary']['calls'],30)

    def test_accept_dismiss_and_no_double_counting(self):
        d=self.dashboard()['optimization_performance']
        self.assertAlmostEqual(d['available_savings'],4.5)
        self.assertIsNone(d['estimated_savings'])
        self.assertEqual(d['unpriced_offers'],1)
        with patch.object(app,'engine',self.engine):
            self.assertEqual(app.decide(app.Decision(ids=['b'],decision='accepted_manual'),self.admin)['updated'],1)
            self.assertEqual(app.decide(app.Decision(ids=['b'],decision='accepted_manual'),self.admin)['updated'],0)
            self.assertEqual(app.decide(app.Decision(ids=['h'],decision='accepted_manual'),self.admin)['updated'],0)
        d=self.dashboard()['optimization_performance']
        self.assertAlmostEqual(d['estimated_savings'],1.8)
        self.assertAlmostEqual(d['available_savings'],2.7)
        with patch.object(app,'engine',self.engine):
            app.decide(app.Decision(ids=['c'],decision='rejected'),self.admin)
        d=self.dashboard()
        self.assertIsNone(d['optimization_performance']['available_savings'])
        self.assertAlmostEqual(d['optimization_performance']['estimated_savings'],1.8)
        self.assertEqual(d['confirmed_savings']['status'],'not_verified')

    def test_empty_and_currency(self):
        empty=self.dashboard(dept='Nonexistent')
        self.assertEqual(empty['summary']['calls'],0)
        self.assertEqual(empty['findings'],[])
        self.assertIsNone(empty['optimization_performance']['available_savings'])
        before=self.dashboard()['summary']['estimated_usd']
        self.conf=dict(self.conf,preferred_currency='USD')
        d=self.dashboard()
        self.assertAlmostEqual(d['summary']['estimated_cost'],before)
        self.assertAlmostEqual(d['optimization_performance']['available_savings'],.05)
        self.conf=dict(self.conf,preferred_currency='INR',fx=None,usd_to_inr=None)
        self.assertIsNone(self.dashboard()['optimization_performance']['available_savings'])

    def test_carbon_30_days(self):
        with patch.object(app,'engine',self.engine),patch.object(app,'settings',return_value=self.conf),patch.object(app,'month_start',return_value=self.start),patch.object(app,'ts',return_value=self.end):
            d=app.carbon_report('monthly',None,None,None,self.admin)
        self.assertEqual(d['summary']['calls'],1500)
        self.assertEqual(len(d['trend']),30)
        self.assertEqual(len(d['models']),2)
        self.assertEqual(max(d['trend'],key=lambda x:x['co2_g'])['date'],'2026-11-21')


if __name__=='__main__':
    unittest.main()

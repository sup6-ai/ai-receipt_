"""Monthly department/team allocations with actual HTTP and filtered dashboard tests."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, select
from sqlalchemy.pool import StaticPool
import function as fn
import main
from store import metadata, orgs, users, events, scoped_budgets


class ScopedBudgetTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        metadata.create_all(self.engine)
        self.owner = dict(id='owner', org_id='o', organisation='A', department='Engineering', team='Core', role='owner', session_kind='web')
        self.user = self.owner
        self.start = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
        self.conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='1000', monthly_token_allowance=None,
                         fx={'rate': 100, 'date': '2026-12-01'}, usd_to_inr=100, budget_usd=10, cross_user_repetition=False, rates={})
        with self.engine.begin() as c:
            c.execute(insert(orgs), [dict(id='o', name='A', config={}), dict(id='other', name='B', config={})])
            rows = [('owner','o','Engineering','Core','owner'), ('eng2','o','Engineering','Ops','member'),
                    ('fin','o','Finance','Core','member'), ('alien','other','Secret','Core','owner')]
            c.execute(insert(users), [dict(id=i,org_id=o,email=f'{i}@example.test',name=i,department=d,team=t,role=r,password='fixture',active=True) for i,o,d,t,r in rows])
            c.execute(insert(events), [dict(id='e'+i,org_id=o,user_id=i,at=self.start+100,source='test',kind='inference',model='test',input_tokens=100,output_tokens=20,failed=False,estimated_usd=cost,dept=d,team=t,member=i,details={})
                                        for (i,o,d,t,_),cost in zip(rows,[1,2,1,None])])
        self.patches = [patch.object(fn,'engine',self.engine),patch.object(fn,'settings',side_effect=lambda *a,**kw: self.conf.copy()),
                        patch.object(fn,'month_start',return_value=self.start),patch.object(fn,'ts',return_value=self.start+86400)]
        for p in self.patches: p.start()
        # Keep the actual web_user and budget_manager dependency chain, replacing only authentication.
        main.app.dependency_overrides[fn.auth] = lambda: self.user
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.app.dependency_overrides.pop(fn.auth,None)
        for p in reversed(self.patches): p.stop()
        self.engine.dispose()

    def allocate(self, dept='Engineering', team='', budget='600', tokens=None, currency='INR'):
        return self.client.put('/api/settings/scoped-budgets', json=dict(department=dept,team=team,monthly_budget=budget,monthly_token_allowance=tokens,budget_currency=currency))

    def report(self, **filters):
        r = self.client.get('/api/dashboard',params=filters)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()['summary']

    def test_department_and_team_totals(self):
        self.assertEqual(self.allocate().status_code,200)
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        a = self.report(dept='Engineering')
        self.assertEqual(a['budget_scope'],'Engineering')
        self.assertEqual(a['remaining_budget'],300)
        self.assertEqual(a['usage_balance']['remaining_percentage'],50)
        self.assertEqual(a['calls'],2)
        b = self.report(dept='Engineering',team='Core')
        self.assertEqual(b['remaining_budget'],100)
        self.assertEqual(b['calls'],1)
        self.assertEqual(self.report()['remaining_budget'],600) # existing organisation budget unchanged
        self.assertFalse(self.report(dept='Finance')['budget_configured'])
        self.assertFalse(self.report(team='Core')['budget_configured']) # shared team name, ambiguous department
        self.assertFalse(self.report(dept='Engineering',member='owner')['budget_configured'])

    def test_token_only_and_remove(self):
        self.assertEqual(self.allocate(budget=None,tokens=1000).status_code,200)
        a = self.report(dept='Engineering')
        self.assertEqual(a['usage_balance']['mode'],'token_allocation')
        self.assertEqual(a['usage_balance']['tokens_remaining'],760)
        self.assertEqual(self.allocate(budget=None,tokens=None).status_code,200)
        self.assertEqual(self.report(dept='Engineering')['usage_balance']['mode'],'usage_only')

    def test_currency_and_partial_pricing(self):
        self.assertEqual(self.allocate(budget='6',currency='USD').status_code,200)
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],300)
        self.conf['preferred_currency']='USD'
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],3)
        self.conf['fx']=None
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],3)
        from sqlalchemy import update
        with self.engine.begin() as c: c.execute(update(events).where(events.c.id=='eeng2').values(estimated_usd=None))
        a=self.report(dept='Engineering')
        self.assertFalse(a['pricing_complete'])
        self.assertTrue(a['usage_balance']['partial'])
        self.assertEqual(a['remaining_budget'],5)

    def test_rbac_and_tenant_isolation(self):
        self.assertEqual(self.allocate().status_code,200)
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        self.assertEqual(self.allocate(dept='Secret').status_code,404)
        self.user=dict(self.owner,role='finance')
        self.assertEqual(self.allocate().status_code,403)
        self.assertEqual(self.client.get('/api/settings/scoped-budgets').status_code,403)
        self.assertEqual(self.report(dept='Engineering')['remaining_budget'],300)
        self.user=dict(self.owner,role='department_head')
        self.assertEqual(self.report()['budget_scope'],'Engineering')
        self.assertEqual(self.report()['remaining_budget'],300)
        self.assertFalse(self.report(dept='Finance')['budget_configured'])
        self.user=dict(self.owner,role='team_lead')
        self.assertEqual(self.report()['remaining_budget'],100)
        self.assertFalse(self.report(team='Ops')['budget_configured'])
        self.user=dict(self.owner,role='member')
        self.assertFalse(self.report(dept='Engineering')['budget_configured'])
        self.user=dict(self.owner,role='finance_manager')
        self.assertEqual(self.allocate(dept='Finance',budget='100').status_code,200)
        self.user=dict(self.owner,id='alien',org_id='other',department='Secret')
        result=self.client.get('/api/settings/scoped-budgets').json()
        self.assertEqual(result['departments'],['Secret'])
        self.assertEqual(result['allocations'],[])
        self.assertFalse(self.report(dept='Engineering')['budget_configured'])
        self.assertEqual(self.allocate().status_code,404)

    def test_validation_and_same_named_teams(self):
        self.assertEqual(self.allocate(budget='-1').status_code,422)
        self.assertEqual(self.allocate(tokens=2.5).status_code,422)
        self.assertEqual(self.allocate(team='Unknown').status_code,404)
        self.assertEqual(self.allocate(team='Core',budget='200').status_code,200)
        self.assertEqual(self.allocate(dept='Finance',team='Core',budget='300').status_code,200)
        self.assertEqual(self.allocate(team='Core',budget='250').status_code,200)
        self.assertEqual(self.report(dept='Engineering',team='Core')['remaining_budget'],150)
        self.assertEqual(self.report(dept='Finance',team='Core')['remaining_budget'],200)
        with self.engine.connect() as c:
            self.assertEqual(len(c.execute(select(scoped_budgets)).all()),2)

if __name__ == '__main__': unittest.main()

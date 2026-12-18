import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from currency import budget_view, usage_balance

class UsageBalanceTests(unittest.TestCase):
    def setUp(self):
        self.conf=dict(preferred_currency='USD',budget_currency='USD',monthly_budget='10',fx=None)
        self.summary=dict(calls=4,priced_calls=4,estimated_usd=6,tokens=12000,token_coverage=4)
    def view(self, summary=None, conf=None, allowed=True):
        c=self.conf if conf is None else conf
        s=self.summary if summary is None else summary
        return usage_balance(budget_view(s,c,allowed),c,allowed,'2027-01-01T00:00:00+00:00')
    def test_budget(self):
        r=self.view();self.assertEqual(r['mode'],'budget');self.assertEqual(r['remaining_percentage'],40);self.assertEqual(r['tokens_remaining'],8000)
    def test_allocation_independent_of_prices(self):
        r=self.view(dict(self.summary,estimated_usd=None,priced_calls=0),dict(self.conf,monthly_token_allowance=20000));self.assertEqual(r['mode'],'token_allocation');self.assertEqual(r['remaining_percentage'],40);self.assertEqual(r['tokens_remaining'],8000)
    def test_partial_budget(self):
        r=self.view(dict(self.summary,priced_calls=3));self.assertTrue(r['partial']);self.assertIsNone(r['tokens_remaining'])
    def test_partial_tokens(self):
        r=self.view(dict(self.summary,token_coverage=2),dict(self.conf,monthly_token_allowance=20000));self.assertTrue(r['partial']);self.assertEqual(r['tokens_remaining'],8000)
    def test_unknown_tokens(self):
        r=self.view(dict(self.summary,token_coverage=0,tokens=0),dict(self.conf,monthly_token_allowance=20000));self.assertIsNone(r['remaining_percentage'])
    def test_no_scope_leak(self):
        r=self.view(conf=dict(self.conf,monthly_token_allowance=20000),allowed=False);self.assertEqual(r['mode'],'usage_only');self.assertIsNone(r['token_limit']);self.assertIsNone(r['remaining_percentage'])
    def test_over_limit(self):
        r=self.view(conf=dict(self.conf,monthly_token_allowance=100));self.assertEqual(r['remaining_percentage'],0);self.assertTrue(r['over_limit'])
    def test_no_limit(self):
        r=self.view(conf=dict(self.conf,monthly_budget=None));self.assertEqual(r['mode'],'usage_only');self.assertIsNone(r['remaining_percentage'])
    def test_zero_calls(self):
        r=self.view(dict(calls=0,priced_calls=0,tokens=0,token_coverage=0,estimated_usd=None));self.assertEqual(r['remaining_percentage'],100);self.assertIsNone(r['tokens_remaining'])

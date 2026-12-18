from pathlib import Path
import sys
import unittest
from decimal import Decimal
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from currency import convert, budget_view, cost_view

class CurrencyViews(unittest.TestCase):
    def test_fixed_inr_budget_and_partial_pricing(self):
        conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='20', fx={'rate':92.51,'date':'2026-12-10'})
        summary = dict(calls=39, priced_calls=37, estimated_usd=.0167947, forecast=None)
        a = budget_view(summary, conf, True)
        self.assertEqual(a['display_budget'],20)
        self.assertAlmostEqual(a['budget_percentage'],7.768388485)
        self.assertFalse(a['pricing_complete'])
        b = budget_view(summary, dict(conf, preferred_currency='USD'), True)
        self.assertAlmostEqual(a['budget_percentage'],b['budget_percentage'])
        self.assertAlmostEqual(b['estimated_cost'],.0167947)
        self.assertEqual(budget_view(summary,dict(conf,fx={'rate':95}),True)['display_budget'],20)
        self.assertIsNone(budget_view(summary,conf,False)['budget_percentage'])
        self.assertIsNone(budget_view(summary,dict(conf,fx=None),True)['estimated_cost'])
    def test_no_pricing(self):
        conf = dict(preferred_currency='USD',budget_currency='USD',monthly_budget='20',fx=None)
        self.assertIsNone(budget_view(dict(calls=2,priced_calls=0,estimated_usd=None),conf,True)['budget_percentage'])
        self.assertEqual(budget_view(dict(calls=0,priced_calls=0,estimated_usd=None),conf,True)['budget_percentage'],0)
    def test_convert_and_preserve_base(self):
        self.assertEqual(convert('0.5','USD','INR',{'rate':92.51}),Decimal('46.255'))
        self.assertIsNone(convert('0.5','USD','INR',None))
        row={'estimated_usd':0.5,'co2_g':2}
        result=cost_view(row,dict(preferred_currency='INR',fx={'rate':92.51}))
        self.assertEqual(result['estimated_usd'],0.5)
        self.assertEqual(result['estimated_cost'],46.255)
        self.assertEqual(result['co2_g'],2)

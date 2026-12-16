# ==============================================================================
# File: tests/test_currency_views.py
# What this file does in our project:
#   Unit tests for backend currency conversion, cost presentation, and budget
#   utilisation calculations in backend/currency.py.
# What it is responsible for:
#   1. Verifying that fixed INR budgets are evaluated accurately against USD
#      usage using FX rates without shifting when the display currency changes.
#   2. Handling missing FX rates, incomplete model pricing, zero-call baselines,
#      and role/visibility flags (show_budget).
#   3. Confirming cost_view() converts USD into the preferred currency while
#      preserving raw estimated_usd and non-monetary fields like co2_g.
# ==============================================================================
# Import Path to compute the backend/ folder path relative to this test file.
from pathlib import Path
# Import sys to insert backend/ onto Python's module search path.
import sys
# Import unittest for test case structure and floating-point / exact assertions.
import unittest
# Import Decimal for exact financial arithmetic checks on convert().
from decimal import Decimal
# Add backend/ to sys.path so we can import our backend currency module directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
# Import the currency conversion and dashboard view helpers under test.
from currency import convert, budget_view, cost_view

# Unit tests for currency conversion and budget percentage math.
class CurrencyViews(unittest.TestCase):
    # Verify fixed-INR budget calculations stay consistent across display currencies, FX changes, and partial pricing.
    def test_fixed_inr_budget_and_partial_pricing(self):
        # Configure an org with a fixed 20 INR monthly budget and an explicit USD->INR FX rate of 92.51.
        conf = dict(preferred_currency='INR', budget_currency='INR', monthly_budget='20', fx={'rate':92.51,'date':'2026-12-10'})
        # Simulate 39 total calls where 37 had known pricing totaling $0.0167947 USD.
        summary = dict(calls=39, priced_calls=37, estimated_usd=.0167947, forecast=None)
        # Compute the budget view in INR with budget visibility enabled (True).
        a = budget_view(summary, conf, True)
        # Display budget stays 20 INR and percentage reflects (0.0167947 * 92.51 / 20) * 100 ≈ 7.768%.
        self.assertEqual(a['display_budget'],20)
        self.assertAlmostEqual(a['budget_percentage'],7.768388485)
        # Because only 37 of 39 calls were priced, pricing_complete must be False.
        self.assertFalse(a['pricing_complete'])
        # Switch display currency to USD while keeping budget_currency in INR.
        b = budget_view(summary, dict(conf, preferred_currency='USD'), True)
        # Budget percentage consumed must stay identical regardless of display currency, while estimated_cost shows USD.
        self.assertAlmostEqual(a['budget_percentage'],b['budget_percentage'])
        self.assertAlmostEqual(b['estimated_cost'],.0167947)
        # Even if the FX rate changes to 95, a fixed INR budget stays 20 INR.
        self.assertEqual(budget_view(summary,dict(conf,fx={'rate':95}),True)['display_budget'],20)
        # When show_budget is False (e.g., restricted member view), budget_percentage must be hidden (None).
        self.assertIsNone(budget_view(summary,conf,False)['budget_percentage'])
        # When FX rate data is unavailable (None), INR estimated_cost cannot be computed and returns None.
        self.assertIsNone(budget_view(summary,dict(conf,fx=None),True)['estimated_cost'])
    # Verify budget_percentage behavior when no calls are priced vs when zero calls occurred.
    def test_no_pricing(self):
        # Configure a 20 USD monthly budget with no FX data needed.
        conf = dict(preferred_currency='USD',budget_currency='USD',monthly_budget='20',fx=None)
        # With 2 calls and 0 priced calls, percentage is unknown (None) rather than misleadingly showing 0%.
        self.assertIsNone(budget_view(dict(calls=2,priced_calls=0,estimated_usd=None),conf,True)['budget_percentage'])
        # With 0 total calls, 0% of the budget has been consumed.
        self.assertEqual(budget_view(dict(calls=0,priced_calls=0,estimated_usd=None),conf,True)['budget_percentage'],0)
    # Verify convert() exact Decimal math and that cost_view() preserves estimated_usd and CO2 fields.
    def test_convert_and_preserve_base(self):
        # Converting $0.50 USD at 92.51 INR/USD yields exact Decimal('46.255').
        self.assertEqual(convert('0.5','USD','INR',{'rate':92.51}),Decimal('46.255'))
        # Missing FX rate returns None rather than raising or guessing a rate.
        self.assertIsNone(convert('0.5','USD','INR',None))
        # Build a sample receipt/summary row containing base USD cost and CO2 emissions in grams.
        row={'estimated_usd':0.5,'co2_g':2}
        # Format the row for an INR-preferring user.
        result=cost_view(row,dict(preferred_currency='INR',fx={'rate':92.51}))
        # Base USD value is preserved, converted estimated_cost is added, and co2_g stays untouched.
        self.assertEqual(result['estimated_usd'],0.5)
        self.assertEqual(result['estimated_cost'],46.255)
        self.assertEqual(result['co2_g'],2)

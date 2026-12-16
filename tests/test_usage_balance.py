# ==============================================================================
# File: tests/test_usage_balance.py
# Purpose: Unit tests for budget_view and usage_balance calculations in
#          backend/currency.py.
# Responsibilities:
#   - Verify remaining percentage and estimated tokens remaining under monetary
#     budget mode vs token_allocation mode vs usage_only mode.
#   - Verify partial pricing and partial token coverage flags behave accurately.
#   - Verify edge cases: unknown tokens, unauthorized scope (`allowed=False`),
#     over-limit clamping, missing limits, and zero-call months.
# ==============================================================================

# Standard library imports for modifying sys.path and running unittest assertions.
import sys, unittest
# Path locates the backend/ directory relative to this test file.
from pathlib import Path
# Prepend backend/ to sys.path so the currency module can be imported directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
# Import the budget projection and usage-balance formatting functions under test.
from currency import budget_view, usage_balance

# Test suite covering every mode and edge case of usage_balance().
class UsageBalanceTests(unittest.TestCase):
    # Initialize baseline USD settings ($10 budget) and a 4-call summary ($6 spent, 12,000 tokens).
    def setUp(self):
        # Baseline currency and $10 USD monthly budget configuration.
        self.conf=dict(preferred_currency='USD',budget_currency='USD',monthly_budget='10',fx=None)
        # Baseline summary: 4 calls, all 4 priced ($6 total) and all 4 with token counts (12,000 total).
        self.summary=dict(calls=4,priced_calls=4,estimated_usd=6,tokens=12000,token_coverage=4)
    # Helper to run budget_view followed by usage_balance with optional overrides.
    def view(self, summary=None, conf=None, allowed=True):
        # Fall back to self.conf when no custom configuration dict is passed.
        c=self.conf if conf is None else conf
        # Fall back to self.summary when no custom usage summary dict is passed.
        s=self.summary if summary is None else summary
        # Compute the budget view and format the resulting usage balance for reset date 2027-01-01.
        return usage_balance(budget_view(s,c,allowed),c,allowed,'2027-01-01T00:00:00+00:00')
    # Verify standard monetary budget mode estimates remaining percentage and remaining token headroom.
    def test_budget(self):
        # With $6 spent of $10 (40% left) and 12,000 tokens used, 40/60 * 12,000 = 8,000 tokens remain.
        r=self.view();self.assertEqual(r['mode'],'budget');self.assertEqual(r['remaining_percentage'],40);self.assertEqual(r['tokens_remaining'],8000)
    # Verify explicit monthly_token_allowance works even when zero calls have USD pricing.
    def test_allocation_independent_of_prices(self):
        # With 20,000 token allowance and 12,000 used (even with estimated_usd=None), 40% / 8,000 remain.
        r=self.view(dict(self.summary,estimated_usd=None,priced_calls=0),dict(self.conf,monthly_token_allowance=20000));self.assertEqual(r['mode'],'token_allocation');self.assertEqual(r['remaining_percentage'],40);self.assertEqual(r['tokens_remaining'],8000)
    # Verify monetary budget with unpriced calls sets partial=True and suppresses token extrapolation.
    def test_partial_budget(self):
        # Only 3 of 4 calls are priced, so partial must be True and tokens_remaining cannot be estimated.
        r=self.view(dict(self.summary,priced_calls=3));self.assertTrue(r['partial']);self.assertIsNone(r['tokens_remaining'])
    # Verify token allocation with incomplete token coverage sets partial=True while keeping known arithmetic.
    def test_partial_tokens(self):
        # Only 2 of 4 calls report tokens, so partial=True while tokens_remaining still reflects 20000 - 12000.
        r=self.view(dict(self.summary,token_coverage=2),dict(self.conf,monthly_token_allowance=20000));self.assertTrue(r['partial']);self.assertEqual(r['tokens_remaining'],8000)
    # Verify token allocation with zero token coverage returns None for remaining_percentage.
    def test_unknown_tokens(self):
        # Calls exist (4) but 0 have token data, so remaining_percentage cannot be computed safely.
        r=self.view(dict(self.summary,token_coverage=0,tokens=0),dict(self.conf,monthly_token_allowance=20000));self.assertIsNone(r['remaining_percentage'])
    # Verify allowed=False hides budget/token limits and falls back to usage_only without leaking scope limits.
    def test_no_scope_leak(self):
        # Unauthorized viewers get usage_only mode with token_limit and remaining_percentage scrubbed to None.
        r=self.view(conf=dict(self.conf,monthly_token_allowance=20000),allowed=False);self.assertEqual(r['mode'],'usage_only');self.assertIsNone(r['token_limit']);self.assertIsNone(r['remaining_percentage'])
    # Verify exceeding a token allowance clamps remaining_percentage at 0 and sets over_limit=True.
    def test_over_limit(self):
        # 12,000 tokens used against a 100-token allowance triggers over_limit=True and 0% remaining.
        r=self.view(conf=dict(self.conf,monthly_token_allowance=100));self.assertEqual(r['remaining_percentage'],0);self.assertTrue(r['over_limit'])
    # Verify missing both monetary budget and token allowance produces usage_only mode.
    def test_no_limit(self):
        # With monthly_budget=None and no token allowance, mode is usage_only and remaining_percentage is None.
        r=self.view(conf=dict(self.conf,monthly_budget=None));self.assertEqual(r['mode'],'usage_only');self.assertIsNone(r['remaining_percentage'])
    # Verify a month with zero calls shows 100% budget remaining and None for extrapolated tokens_remaining.
    def test_zero_calls(self):
        # Zero calls means 100% monetary budget left, but tokens_remaining is None without burn-rate history.
        r=self.view(dict(calls=0,priced_calls=0,tokens=0,token_coverage=0,estimated_usd=None));self.assertEqual(r['remaining_percentage'],100);self.assertIsNone(r['tokens_remaining'])

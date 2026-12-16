# ==============================================================================
# File: tests/test_dynamic_pricing.py
# What this file does in our project:
#   This file contains unit tests for our dynamic model pricing and reference-data
#   validation subsystem in the backend.
# What it is responsible for:
#   It verifies that public API reference pricing calculates expected token costs
#   and explicitly tags them as reference estimates (not platform invoices),
#   rejects stale/mismatched/out-of-context lookups, prioritizes static platform
#   reference rates when configured, and rejects malformed model price catalogues.
# ==============================================================================

# Import sys for modifying the import path and unittest for defining and running test cases.
import sys, unittest
# Import Path to locate the repository's backend/ folder in a platform-independent way.
from pathlib import Path
# Import datetime and timezone so we can construct deterministic UTC timestamps for price snapshot tests.
from datetime import datetime, timezone
# Import patch so we can mock price.get_model_prices instead of making network or disk requests.
from unittest.mock import patch
# Add the backend/ directory to sys.path so reference_data and price modules can be imported directly.
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
# Import validate_models to test schema and sanity validation of raw model pricing catalogues.
from reference_data import validate_models
# Import resolve_price (finds applicable pricing tier) and estimate_usage_cost (computes USD cost for a usage row).
from price import resolve_price, estimate_usage_cost

# Test suite for dynamic pricing lookup, cost estimation, and catalogue validation.
class DynamicPricing(unittest.TestCase):
    # Prepare a fixed UTC date, timestamp, sample model, and validated price snapshot before each test method runs.
    def setUp(self):
        # Define the snapshot calendar date string matching our test timestamp.
        self.day='2026-12-10'
        # Compute a UTC Unix timestamp at noon on 2026-12-10 so time-window checks are deterministic.
        self.at=datetime(2026,12,10,12,tzinfo=timezone.utc).timestamp()
        # Choose a specific OpenAI model identifier for testing public reference rates.
        self.model='gpt-4o-mini-2024-07-18'
        # Build a minimal raw catalogue entry containing mode, provider, per-token input/output/cache-read prices, and context limit.
        self.raw={self.model:{'mode':'chat','litellm_provider':'openai','input_cost_per_token':.00000015,'output_cost_per_token':.00000060,'cache_read_input_token_cost':.000000075,'max_input_tokens':128000}}
        # Validate the raw dictionary via validate_models and bundle it with the snapshot date.
        self.snapshot={'date':self.day,'models':validate_models(self.raw)}
    # Test that public API reference estimates compute the right USD value and clearly state they are not actual billing invoices.
    def test_dynamic_reference_is_not_invoice(self):
        # Patch get_model_prices to return our controlled test snapshot instead of fetching external reference files.
        with patch('price.get_model_prices',return_value=self.snapshot):
            # Create a representative telemetry usage row with 1000 input tokens, 500 output tokens, and 0 cached tokens.
            row=dict(source='copilot-otel',model=self.model,at=self.at,input_tokens=1000,output_tokens=500,cached_tokens=0,details={})
            # Verify cost = (1000 * 0.00000015) + (500 * 0.00000060) = 0.00015 + 0.00030 = 0.00045 USD.
            self.assertAlmostEqual(estimate_usage_cost(row),.00045)
            # Verify the attached pricing metadata marks the source as 'public_api_reference'.
            self.assertEqual(row['details']['pricing']['kind'],'public_api_reference')
            # Verify the price_basis explanation explicitly states this is not platform billing.
            self.assertIn('not platform billing',row['details']['price_basis'])
            # Verify that missing/unknown cached_tokens (None) prevents returning a misleading partial cost estimate.
            self.assertIsNone(estimate_usage_cost(row|{'cached_tokens':None,'details':{}}))
    # Test that resolve_price returns None when the timestamp, telemetry source, model name, or token count is unverified/invalid.
    def test_reject_unverified_history_or_provider(self):
        # Patch get_model_prices with our single-day snapshot.
        with patch('price.get_model_prices',return_value=self.snapshot):
            # Reject a timestamp from 24 hours earlier (86400 seconds) that does not match the snapshot's date.
            self.assertIsNone(resolve_price('copilot-otel',self.model,self.at-86400,1000,False))
            # Reject an incompatible/unrecognized telemetry source ('claude-otel') for an OpenAI model.
            self.assertIsNone(resolve_price('claude-otel',self.model,self.at,1000,False))
            # Reject an unknown model identifier that is not present in the catalogue.
            self.assertIsNone(resolve_price('copilot-otel',self.model+'-unknown',self.at,1000,False))
            # Reject a request whose 200,000 input tokens exceed the model's 128,000 max_input_tokens context limit.
            self.assertIsNone(resolve_price('copilot-otel',self.model,self.at,200000,False))
    # Test that built-in static platform reference pricing takes priority when resolving a platform-defined model.
    def test_static_platform_reference_priority(self):
        # Patch get_model_prices so the dynamic snapshot is available, then confirm static platform_reference still wins for mai-code-2-flash.
        with patch('price.get_model_prices',return_value=self.snapshot):
            # Assert resolve_price returns kind='platform_reference' for the platform model 'mai-code-2-flash'.
            self.assertEqual(resolve_price('copilot-otel','mai-code-2-flash',self.at,100)['kind'],'platform_reference')
    # Test that validate_models raises ValueError on negative token prices or empty catalogues.
    def test_invalid_catalogue(self):
        # Confirm a negative input_cost_per_token (-1) triggers a ValueError during validation.
        with self.assertRaises(ValueError):validate_models({'bad':{'mode':'chat','litellm_provider':'openai','input_cost_per_token':-1,'output_cost_per_token':1}})
        # Confirm an empty model dictionary ({}) is rejected with a ValueError.
        with self.assertRaises(ValueError):validate_models({})

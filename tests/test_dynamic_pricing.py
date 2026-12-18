import sys, unittest
from pathlib import Path
from datetime import datetime, timezone, date
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from reference_data import validate_models
from price import resolve_price, estimate_usage_cost

class DynamicPricing(unittest.TestCase):
    def setUp(self):
        self.day='2026-12-10'
        self.at=datetime(2026,12,10,12,tzinfo=timezone.utc).timestamp()
        self.model='gpt-4o-mini-2024-07-18'
        class SnapshotClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 10, 12, tzinfo=tz)
        clock = patch('price.datetime', SnapshotClock)
        clock.start()
        self.addCleanup(clock.stop)
        self.raw={self.model:{'mode':'chat','litellm_provider':'openai','input_cost_per_token':.00000015,'output_cost_per_token':.00000060,'cache_read_input_token_cost':.000000075,'max_input_tokens':128000}}
        self.snapshot={'date':self.day,'models':validate_models(self.raw)}
    def test_dynamic_reference_is_not_invoice(self):
        with patch('price.get_model_prices',return_value=self.snapshot):
            row=dict(source='copilot-otel',model=self.model,at=self.at,input_tokens=1000,output_tokens=500,cached_tokens=0,details={})
            self.assertAlmostEqual(estimate_usage_cost(row),.00045)
            self.assertEqual(row['details']['pricing']['kind'],'public_api_reference')
            self.assertIn('not platform billing',row['details']['price_basis'])
            incomplete=row|{'cached_tokens':None,'details':{}}
            self.assertAlmostEqual(estimate_usage_cost(incomplete),.00045)
            self.assertIn('conservative upper estimate',incomplete['details']['price_basis'])
    def test_historical_rates_are_labeled_and_provider_is_respected(self):
        with patch('price.get_model_prices',return_value=self.snapshot):
            historical=resolve_price('copilot-otel',self.model,self.at-86400,1000,False)
            self.assertEqual(historical['kind'],'current_public_reference')
            self.assertEqual(historical['snapshot'],self.day)
            self.assertIsNone(resolve_price('claude-otel',self.model,self.at,1000,False))
            self.assertIsNone(resolve_price('copilot-otel',self.model+'-unknown',self.at,1000,False))
            self.assertIsNone(resolve_price('copilot-otel',self.model,self.at,200000,False))
    def test_static_platform_reference_priority(self):
        with patch('price.get_model_prices',return_value=self.snapshot):
            self.assertEqual(resolve_price('copilot-otel','mai-code-2-flash',self.at,100)['kind'],'platform_reference')
    def test_missing_cache_counts_keep_a_labeled_estimate(self):
        with patch('price.get_model_prices',return_value=self.snapshot):
            row=dict(source='copilot-otel',model=self.model,at=self.at,input_tokens=1000,output_tokens=500,cached_tokens=None,cache_write=0,details={})
            self.assertAlmostEqual(estimate_usage_cost(row),.00045)
            self.assertIn('conservative upper estimate',row['details']['price_basis'])
    def test_exact_catalog_price_for_generic_clients_and_ambiguous_ids(self):
        raw={
            'gpt-4o-mini':{'mode':'chat','litellm_provider':'openai','input_cost_per_token':.00000015,'output_cost_per_token':.00000060},
            'openai/ambiguous-model':{'mode':'chat','litellm_provider':'openai','input_cost_per_token':.00000015,'output_cost_per_token':.00000060},
            'anthropic/ambiguous-model':{'mode':'chat','litellm_provider':'anthropic','input_cost_per_token':.00000030,'output_cost_per_token':.00000150},
        }
        snapshot={'date':self.day,'models':validate_models(raw)}
        with patch('price.get_model_prices',return_value=snapshot):
            row={'source':'opencode-otel','model':'gpt-4o-mini@v1','at':self.at,'input_tokens':1000,'output_tokens':500,'cached_tokens':0,'cache_write':0,'details':{}}
            self.assertAlmostEqual(estimate_usage_cost(row),.00045)
            self.assertEqual(row['details']['pricing']['provider'],'openai')
            self.assertEqual(resolve_price('copilot-otel','gpt-4o-mini',self.at,1000,False)['provider'],'openai')
            self.assertIsNone(resolve_price('opencode-otel','ambiguous-model',self.at,1000,False))
            self.assertIsNone(resolve_price('openai-otel','anthropic/ambiguous-model',self.at,1000,False))
    def test_invalid_catalogue(self):
        with self.assertRaises(ValueError):validate_models({'bad':{'mode':'chat','litellm_provider':'openai','input_cost_per_token':-1,'output_cost_per_token':1}})
        with self.assertRaises(ValueError):validate_models({})

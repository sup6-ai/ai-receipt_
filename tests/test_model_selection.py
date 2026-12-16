# ==============================================================================
# File: tests/test_model_selection.py
# Purpose: Unit tests for complexity-based LLM model selection and router
#          threshold calibration logic.
# Responsibility: Verify that select_model() routes across small/moderate/strong
#                 tiers, enforces billing/context/revision/completeness guards,
#                 and that evaluate_router.choose() calibrates thresholds cleanly.
# ==============================================================================

# Import sys and unittest for adjusting import paths and running test assertions.
import sys, unittest
# Import Path to locate the repository root directory cleanly.
from pathlib import Path
# Resolve the repository root and prepend backend/ so model_selection and evaluate_router can be imported.
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
# Import select_model, the core backend function that picks a cheaper compatible model when safe.
from model_selection import select_model
# Import choose, the router threshold calibration helper evaluated on labeled score rows.
from evaluate_router import choose
# Test suite verifying tier routing, constraint checks, fail-closed guards, and router calibration.
class RouterTests(unittest.TestCase):
    # Initialize a valid 3-tier model catalog, routing policy, rate table, and request metadata for each test.
    def setUp(self):
        # Define a 40-char router revision hash, evaluation ID, and small/moderate/strong catalog entries.
        self.rev='a'*40;self.eid='test';self.models={k:{'tier':k,'billing':'token','context_limit':4096,'capabilities':['text'],'evaluation_id':self.eid} for k in ('small','moderate','strong')}
        # Build routing config with small_max=0.3, moderate_max=0.7, matching revision/eval IDs, and rising per-tier rates.
        self.conf={'routing_enabled':True,'model_catalogue':{'tool':self.models},'routing_policies':{'tool':{'small_max':.3,'moderate_max':.7,'evaluation_id':self.eid,'router_revision':self.rev}},'rates':{k:{'input':n,'output':n*2} for k,n in zip(self.models,(1,3,9))}}
        # Define complete request metadata for platform 'tool' currently targeting 'strong' with all 3 models available.
        self.meta={'platform':'tool','model':'strong','routing_context_complete':True,'available_model_ids':list(self.models)}
    # Verify complexity scores 0.1, 0.5, and 0.9 select 'small', 'moderate', and None (keep 'strong'), respectively.
    def test_three_tiers(self):
        # Score 0.1 <= small_max (0.3) should route down to 'small'.
        self.assertEqual(select_model(self.meta,self.conf,.1,self.rev)['model'],'small')
        # Score 0.5 (> 0.3 and <= 0.7) should route down to 'moderate'.
        self.assertEqual(select_model(self.meta,self.conf,.5,self.rev)['model'],'moderate')
        # Score 0.9 (> 0.7) exceeds moderate_max, so no downgrade recommendation is emitted.
        self.assertIsNone(select_model(self.meta,self.conf,.9,self.rev))
    # Verify incompatible billing models or insufficient context limits disqualify candidate tiers safely.
    def test_incompatible_and_billing(self):
        # Change 'small' to subscription billing so token-billed downgrade falls back to 'moderate'.
        self.models['small']['billing']='subscription';self.assertEqual(select_model(self.meta,self.conf,.1,self.rev)['model'],'moderate')
        # Shrink 'moderate' context_limit below request requirements so neither smaller tier qualifies (returns None).
        self.models['moderate']['context_limit']=1024;self.assertIsNone(select_model(self.meta,self.conf,.1,self.rev))
    # Verify router fails closed (returns None) on revision mismatch, incomplete context, or missing score.
    def test_revision_and_missing_context(self):
        # Mismatched router_revision string must abort routing and return None.
        self.assertIsNone(select_model(self.meta,self.conf,.1,'wrong'))
        # Incomplete routing context metadata must fail closed and return None.
        self.assertIsNone(select_model(self.meta|{'routing_context_complete':False},self.conf,.1,self.rev))
        # Missing complexity score (None) must fail closed and return None.
        self.assertIsNone(select_model(self.meta,self.conf,None,self.rev))
    # Verify choose() finds passing router thresholds on a synthetic labeled calibration dataset.
    def test_calibration_fixture(self):
        # Algorithm fixture only, not model evaluation evidence.
        # Construct 6 synthetic rows whose tier pass flags align cleanly with cutoffs 0.3 and 0.7.
        rows=[{'score':s,'small_ok':s<.3,'moderate_ok':s<.7,'strong_ok':True} for s in [.1,.2,.4,.5,.8,.9]]
        # Assert choose() certifies that the calibrated thresholds pass the accuracy target (1).
        self.assertTrue(choose(rows,rows,1)['passes_target'])

import sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'backend'))
from model_selection import select_model
from evaluate_router import choose
class RouterTests(unittest.TestCase):
    def setUp(self):
        self.rev='a'*40;self.eid='test';self.models={k:{'tier':k,'billing':'token','context_limit':4096,'capabilities':['text'],'evaluation_id':self.eid} for k in ('small','moderate','strong')}
        self.conf={'routing_enabled':True,'model_catalogue':{'tool':self.models},'routing_policies':{'tool':{'small_max':.3,'moderate_max':.7,'evaluation_id':self.eid,'router_revision':self.rev}},'rates':{k:{'input':n,'output':n*2} for k,n in zip(self.models,(1,3,9))}}
        self.meta={'platform':'tool','model':'strong','routing_context_complete':True,'available_model_ids':list(self.models)}
    def test_three_tiers(self):
        self.assertEqual(select_model(self.meta,self.conf,.1,self.rev)['model'],'small')
        self.assertEqual(select_model(self.meta,self.conf,.5,self.rev)['model'],'moderate')
        self.assertIsNone(select_model(self.meta,self.conf,.9,self.rev))
    def test_incompatible_and_billing(self):
        self.models['small']['billing']='subscription';self.assertEqual(select_model(self.meta,self.conf,.1,self.rev)['model'],'moderate')
        self.models['moderate']['context_limit']=1024;self.assertIsNone(select_model(self.meta,self.conf,.1,self.rev))
    def test_revision_and_missing_context(self):
        self.assertIsNone(select_model(self.meta,self.conf,.1,'wrong'))
        self.assertIsNone(select_model(self.meta|{'routing_context_complete':False},self.conf,.1,self.rev))
        self.assertIsNone(select_model(self.meta,self.conf,None,self.rev))
    def test_calibration_fixture(self):
        # Algorithm fixture only, not model evaluation evidence.
        rows=[{'score':s,'small_ok':s<.3,'moderate_ok':s<.7,'strong_ok':True} for s in [.1,.2,.4,.5,.8,.9]]
        self.assertTrue(choose(rows,rows,1)['passes_target'])

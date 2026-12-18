"""New merge regressions. Real local Git filesystem, no paid provider calls."""
import sys,os,json,tempfile,subprocess,unittest,asyncio,types
from datetime import datetime,timezone
from pathlib import Path
from unittest.mock import patch,AsyncMock
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'integration'),str(ROOT/'backend')]
from price import get_model_price,estimate_usage_cost
from environment import proxy
from reference_data import validate
from hook import rewrite_transformed
from features import shorten
from repo_indexer.engine import RepoIndexEngine
from workspace_context import propose
from copilot_exec import enabled_ids,execute
from analysis_rules import fingerprint

def ts(day):return datetime.fromisoformat(day+'T12:00:00+00:00').timestamp()
class V4(unittest.TestCase):
    def test_official_price_windows(self):
        self.assertEqual(get_model_price('copilot-otel','mai-code-2-flash@v1',ts('2026-12-09'),20000),{'input':.05,'output':.25,'cached':.005})
        self.assertEqual(get_model_price('copilot-otel','mai-code-2-flash',ts('2027-05-17'),10)['input'],.1)
        self.assertIsNone(get_model_price('other','mai-code-2-flash',ts('2026-12-09'),10))
        self.assertIsNone(get_model_price('copilot-otel','invented-model',ts('2026-12-09'),10))
    def test_cache_price(self):
        row={'source':'copilot-otel','model':'mai-code-2-flash','at':ts('2026-12-09'),'input_tokens':16663,'output_tokens':44,'cached_tokens':15872,'cache_write':0}
        self.assertAlmostEqual(estimate_usage_cost(row),(.05*791+.005*15872+.25*44)/1e6)
        self.assertAlmostEqual(estimate_usage_cost(row|{'cached_tokens':None}),(.05*16663+.25*44)/1e6)
    def test_proxy(self):
        energy,co2=proxy({'input_tokens':10000,'output_tokens':500});self.assertAlmostEqual(energy,.0024);self.assertAlmostEqual(co2,.0024*.435)
        self.assertEqual(proxy({'input_tokens':1,'output_tokens':None}),(None,None))
    def test_fx(self):
        today=datetime.now(timezone.utc).date().isoformat();self.assertEqual(validate({'date':today,'rate':90,'base':'USD','quote':'INR'})['rate'],90)
        for change in ({'date':'1999-01-01'},{'rate':-1},{'quote':'EUR'}):
            with self.assertRaises(ValueError):validate({'date':today,'rate':90,'base':'USD','quote':'INR'}|change)
    def test_compression_rewrite(self):
        p='Could you please explain this in order to learn';q=shorten(p);self.assertLess(len(q),len(p));self.assertEqual(rewrite_transformed(p,'Context\n'+p+'\nKeep context',q),'Context\n'+q+'\nKeep context');self.assertIsNone(rewrite_transformed(p,p+'\n'+p,q));self.assertIsNone(rewrite_transformed(p,'Context: '+p,q))
    def test_repo(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/'repo';root.mkdir();subprocess.run(['git','init','-q',str(root)],check=True)
            (root/'search.py').write_text('def binary_search(values, target):\n    return target in values\n')
            (root/'secret.py').write_text('password = "confidential123"\n');(root/'.env').write_text('TOKEN=private');(root/'untracked.py').write_text('def private_function(): pass')
            subprocess.run(['git','-C',str(root),'add','search.py','secret.py','.env'],check=True)
            e=RepoIndexEngine(str(root),Path(d)/'index');data=e.build_or_update();self.assertEqual(data['stats']['indexed'],1);self.assertEqual(e.build_or_update()['stats']['cached'],1)
            self.assertEqual(e.search('binary_search')[0]['file_path'],'search.py');self.assertNotIn('confidential123',e.index_file.read_text());self.assertNotIn('untracked.py',e.index_file.read_text());self.assertNotIn('return target in values',e.index_file.read_text())
            with patch('workspace_context.HOME',Path(d)/'user'):
                cfg={'repo_index':True,'url':'http://localhost:8000','user':{'id':'u'}};res=propose(cfg,{'cwd':str(root)},'Where is binary_search function?');self.assertIn('search.py:',res);self.assertIsNone(propose(cfg|{'repo_index':False},{'cwd':str(root)},'Where is binary_search function?'))
            (root/'search.py').write_text('def another_function(): pass\n');self.assertEqual(e.build_or_update()['stats']['indexed'],1)
    def test_sdk_execution_contract(self):
        ns=types.SimpleNamespace
        def model(id,state):return ns(id=id,policy=ns(state=state))
        models=[model('current','enabled'),model('cheaper','enabled'),model('restricted','disabled'),model('unknown',None)]
        self.assertEqual(enabled_ids(models),['cheaper','current'])
        class Session:
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            send_and_wait=AsyncMock(return_value='answer')
        session=Session();client=ns(list_models=AsyncMock(return_value=models),create_session=AsyncMock(return_value=session))
        rpc=types.ModuleType('copilot.rpc');rpc.PermissionDecisionReject=lambda **kwargs:kwargs
        finding={'id':'f','kind':'model_switch','comparison':{'after':{'model':'cheaper'}}}
        with patch.dict(sys.modules,{'copilot.rpc':rpc}),patch('copilot_exec.analyse_prompt',return_value=({'findings':[finding]},'prompt')),patch('copilot_exec.record_decision'):
            selected,result=asyncio.run(execute(client,'Explain Python','current',config={},review=lambda *a,**k:{'status':'accepted_manual'}));self.assertEqual(selected,'cheaper');self.assertEqual(result,'answer');self.assertEqual(client.create_session.call_args.kwargs['model'],'cheaper');session.send_and_wait.assert_awaited_once_with('Explain Python')
            with self.assertRaises(ValueError):asyncio.run(execute(client,'Explain Python','restricted',config={}))
        self.assertEqual(client.create_session.await_count,1)
if __name__=='__main__':unittest.main()

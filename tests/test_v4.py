# ==============================================================================
# File: tests/test_v4.py
# Purpose: Regression test suite covering v4 features across backend pricing,
#          environmental impact estimation, FX validation, prompt compression
#          rewriting, Git-backed repo indexing, and Copilot SDK execution.
# Responsibilities:
#   - Verify date-windowed model pricing and cached-token cost estimation.
#   - Verify energy/CO2 proxy calculations and strict FX rate validation.
#   - Verify safe in-place prompt rewrite substitution without altering context.
#   - Verify RepoIndexEngine respects Git tracking, hides secrets/bodies, and
#     updates incrementally when tracked files change.
#   - Verify copilot_exec filters enabled models, applies accepted model switches,
#     and rejects disabled models.
# ==============================================================================
"""New merge regressions. Real local Git filesystem, no paid provider calls."""
# Standard library modules for paths, temp dirs, git subprocesses, async mocks, and types.
import sys,os,json,tempfile,subprocess,unittest,asyncio,types
# datetime and timezone generate UTC timestamps for pricing windows and today's FX date.
from datetime import datetime,timezone
# Path handles cross-platform repository and temp directory paths.
from pathlib import Path
# patch and AsyncMock stub out Copilot SDK calls, HOME dir, and prompt analysis.
from unittest.mock import patch,AsyncMock
# Resolve repo root and prepend both integration/ and backend/ to sys.path.
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'integration'),str(ROOT/'backend')]
# Import backend model pricing lookup and usage cost estimator.
from price import get_model_price,estimate_usage_cost
# Import energy and carbon footprint estimation proxy from backend/environment.py.
from environment import proxy
# Import FX reference data validator from backend/reference_data.py.
from reference_data import validate
# Import context-safe prompt replacement helper from integration/hook.py.
from hook import rewrite_transformed
# Import deterministic prompt compressor from integration/features.py.
from features import shorten
# Import the Git-aware local repository indexer from integration/repo_indexer/engine.py.
from repo_indexer.engine import RepoIndexEngine
# Import workspace context proposer that queries the repo index.
from workspace_context import propose
# Import Copilot SDK model filter and execution wrapper.
from copilot_exec import enabled_ids,execute
# Import prompt fingerprint helper (imported alongside integration modules).
from analysis_rules import fingerprint

# Helper converting an ISO date string (YYYY-MM-DD) into a midday UTC Unix timestamp.
def ts(day):return datetime.fromisoformat(day+'T12:00:00+00:00').timestamp()
# Regression test suite for v4 backend and integration features.
class V4(unittest.TestCase):
    # Verify versioned model pricing windows, effective dates, and unknown source/model rejection.
    def test_official_price_windows(self):
        # Confirm @v1 suffix strips cleanly and returns the 2026-12-09 pricing tier.
        self.assertEqual(get_model_price('copilot-otel','mai-code-2-flash@v1',ts('2026-12-09'),20000),{'input':.05,'output':.25,'cached':.005})
        # Confirm a later effective date (2027-05-17) picks up the updated 0.1 input rate.
        self.assertEqual(get_model_price('copilot-otel','mai-code-2-flash',ts('2027-05-17'),10)['input'],.1)
        # Confirm an unsupported source returns None instead of guessing a price.
        self.assertIsNone(get_model_price('other','mai-code-2-flash',ts('2026-12-09'),10))
        # Confirm an unknown model name returns None.
        self.assertIsNone(get_model_price('copilot-otel','invented-model',ts('2026-12-09'),10))
    # Verify cached tokens are billed at the cached rate rather than full input rate, and None fails safely.
    def test_cache_price(self):
        # Build a usage row with 16,663 total input tokens (15,872 cached + 791 uncached) and 44 output.
        row={'source':'copilot-otel','model':'mai-code-2-flash','at':ts('2026-12-09'),'input_tokens':16663,'output_tokens':44,'cached_tokens':15872,'cache_write':0}
        # Confirm estimated cost bills 791 uncached at 0.05, 15,872 cached at 0.005, and 44 output at 0.25 per 1M.
        self.assertAlmostEqual(estimate_usage_cost(row),(.05*791+.005*15872+.25*44)/1e6)
        # Missing cached_tokens (None) must return None rather than silently charging full input price.
        self.assertIsNone(estimate_usage_cost(row|{'cached_tokens':None}))
    # Verify energy (kWh) and CO2 emissions proxy math and None handling for missing output tokens.
    def test_proxy(self):
        # Confirm 10,000 input + 500 output tokens yields 0.0024 kWh and 0.0024 * 0.435 kg CO2.
        energy,co2=proxy({'input_tokens':10000,'output_tokens':500});self.assertAlmostEqual(energy,.0024);self.assertAlmostEqual(co2,.0024*.435)
        # Incomplete token counts (output_tokens=None) must return (None, None).
        self.assertEqual(proxy({'input_tokens':1,'output_tokens':None}),(None,None))
    # Verify FX rate validation accepts today's USD->INR quote and rejects stale, negative, or wrong-currency rows.
    def test_fx(self):
        # Compute today's UTC date string and verify a valid USD->INR record passes validation.
        today=datetime.now(timezone.utc).date().isoformat();self.assertEqual(validate({'date':today,'rate':90,'base':'USD','quote':'INR'})['rate'],90)
        # Confirm stale date (1999), negative rate (-1), and unsupported quote currency (EUR) all raise ValueError.
        for change in ({'date':'1999-01-01'},{'rate':-1},{'quote':'EUR'}):
            # Each invalid variation must be rejected by reference_data.validate().
            with self.assertRaises(ValueError):validate({'date':today,'rate':90,'base':'USD','quote':'INR'}|change)
    # Verify prompt compression replacement only rewrites unambiguous standalone lines.
    def test_compression_rewrite(self):
        # Shorten a verbose prompt and confirm exact-line replacement works while ambiguous/inline cases return None.
        p='Could you please explain this in order to learn';q=shorten(p);self.assertLess(len(q),len(p));self.assertEqual(rewrite_transformed(p,'Context\n'+p+'\nKeep context',q),'Context\n'+q+'\nKeep context');self.assertIsNone(rewrite_transformed(p,p+'\n'+p,q));self.assertIsNone(rewrite_transformed(p,'Context: '+p,q))
    # Verify RepoIndexEngine indexes tracked code symbols, skips secrets/untracked files, and updates incrementally.
    def test_repo(self):
        # Create an isolated temporary directory for a real Git repo and local index storage.
        with tempfile.TemporaryDirectory() as d:
            # Initialize a real Git repository inside temp/repo.
            root=Path(d)/'repo';root.mkdir();subprocess.run(['git','init','-q',str(root)],check=True)
            # Write a normal Python module containing a searchable binary_search function.
            (root/'search.py').write_text('def binary_search(values, target):\n    return target in values\n')
            # Write a secret file, a .env file, and an untracked Python file to test exclusion rules.
            (root/'secret.py').write_text('password = "confidential123"\n');(root/'.env').write_text('TOKEN=private');(root/'untracked.py').write_text('def private_function(): pass')
            # Stage search.py, secret.py, and .env in Git, leaving untracked.py untracked.
            subprocess.run(['git','-C',str(root),'add','search.py','secret.py','.env'],check=True)
            # Build the repo index once (1 file indexed), then rebuild immediately (1 file cached).
            e=RepoIndexEngine(str(root),Path(d)/'index');data=e.build_or_update();self.assertEqual(data['stats']['indexed'],1);self.assertEqual(e.build_or_update()['stats']['cached'],1)
            # Verify binary_search resolves to search.py while secret values, untracked files, and function bodies are excluded.
            self.assertEqual(e.search('binary_search')[0]['file_path'],'search.py');self.assertNotIn('confidential123',e.index_file.read_text());self.assertNotIn('untracked.py',e.index_file.read_text());self.assertNotIn('return target in values',e.index_file.read_text())
            # Redirect workspace_context.HOME to verify propose() returns search.py hits only when repo_index=True.
            with patch('workspace_context.HOME',Path(d)/'user'):
                # Run propose() with repo_index enabled and disabled to verify gating.
                cfg={'repo_index':True,'url':'http://localhost:8000','user':{'id':'u'}};res=propose(cfg,{'cwd':str(root)},'Where is binary_search function?');self.assertIn('search.py:',res);self.assertIsNone(propose(cfg|{'repo_index':False},{'cwd':str(root)},'Where is binary_search function?'))
            # Modify search.py and confirm the next build_or_update re-indexes the 1 changed file.
            (root/'search.py').write_text('def another_function(): pass\n');self.assertEqual(e.build_or_update()['stats']['indexed'],1)
    # Verify Copilot SDK wrapper filters enabled models, honours accepted model switches, and blocks disabled models.
    def test_sdk_execution_contract(self):
        # Alias SimpleNamespace for building concise mock model and client objects.
        ns=types.SimpleNamespace
        # Helper constructing a mock Copilot model descriptor with an id and policy state.
        def model(id,state):return ns(id=id,policy=ns(state=state))
        # Build a mixed list containing two enabled models, one disabled model, and one unknown-state model.
        models=[model('current','enabled'),model('cheaper','enabled'),model('restricted','disabled'),model('unknown',None)]
        # Confirm enabled_ids() returns only sorted enabled model IDs.
        self.assertEqual(enabled_ids(models),['cheaper','current'])
        # Minimal async context manager stub representing an active Copilot SDK session.
        class Session:
            # Enter the async session context and return self.
            async def __aenter__(self):return self
            # Exit the async session context cleanly.
            async def __aexit__(self,*args):pass
            # AsyncMock simulating sending a prompt and awaiting the assistant's reply.
            send_and_wait=AsyncMock(return_value='answer')
        # Instantiate the stub session and a mock Copilot client exposing list_models and create_session.
        session=Session();client=ns(list_models=AsyncMock(return_value=models),create_session=AsyncMock(return_value=session))
        # Create a fake copilot.rpc module providing PermissionDecisionReject for copilot_exec imports.
        rpc=types.ModuleType('copilot.rpc');rpc.PermissionDecisionReject=lambda **kwargs:kwargs
        # Simulate analyse_prompt recommending a switch from 'current' to 'cheaper'.
        finding={'id':'f','kind':'model_switch','comparison':{'after':{'model':'cheaper'}}}
        # Patch sys.modules, prompt analysis, and decision recording so execute() runs completely offline.
        with patch.dict(sys.modules,{'copilot.rpc':rpc}),patch('copilot_exec.analyse_prompt',return_value=({'findings':[finding]},'prompt')),patch('copilot_exec.record_decision'):
            # Execute with an accepting review callback: confirm session runs with 'cheaper' and returns 'answer'.
            selected,result=asyncio.run(execute(client,'Explain Python','current',config={},review=lambda *a,**k:{'status':'accepted_manual'}));self.assertEqual(selected,'cheaper');self.assertEqual(result,'answer');self.assertEqual(client.create_session.call_args.kwargs['model'],'cheaper');session.send_and_wait.assert_awaited_once_with('Explain Python')
            # Requesting a disabled model ('restricted') must raise ValueError before creating a session.
            with self.assertRaises(ValueError):asyncio.run(execute(client,'Explain Python','restricted',config={}))
        # Confirm create_session was awaited only once (the rejected 'restricted' call never opened a session).
        self.assertEqual(client.create_session.await_count,1)
# Allow running this regression suite directly via `python tests/test_v4.py`.
if __name__=='__main__':unittest.main()

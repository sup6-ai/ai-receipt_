"""Run from AI Receipt root. Read-only diagnostics; never prints credentials."""
import subprocess, sys
from pathlib import Path
root=Path(__file__).resolve().parent
sys.path.insert(0,str(root/'integration'))
from client import load, request, HOME

def main():
    print('Python:',sys.version.split()[0])
    try:
        cfg=load()
        print('Paired:',bool(cfg.get('token')))
        for k in ('cache_enabled','auto_cache','cache_policy_v2','matching_consent','auto_share_answers','legacy','routing_consent'):
            print(k,':',bool(cfg.get(k)))
        try:
            me=request('/api/me',config=cfg)
            print('Device authentication:', 'OK' if isinstance(me,dict) else 'Unexpected response')
        except Exception as e: print('Device authentication failed:',type(e).__name__,getattr(e,'code',''))
    except Exception as e: print('Pairing configuration unavailable:',type(e).__name__)
    failures=[]
    for f in ('test_dynamic_matching.py','test_native_shared_reuse.py','test_auto_cache.py','test_hybrid_compression.py','test_model_selection.py','test_account_preferences.py','test_account_auto_reuse.py','test_v4.py'):
        if not (root/'tests'/f).is_file(): print('Missing:',f); failures.append(f); continue
        print('\n===',f,'===',flush=True)
        rc=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-p',f],cwd=root).returncode
        if rc: failures.append(f)
    print('\nFailed or unavailable suites:',', '.join(failures) or 'none')
    print('These tests do not prove live Copilot cancellation or actual token savings.')
    print('Capture log:',HOME/'cache_debug.log')
    return bool(failures)
if __name__=='__main__': sys.exit(main())

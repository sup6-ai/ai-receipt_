"""Run from AI Receipt root. Read-only diagnostics; never prints credentials."""
# ==============================================================================
# File: check_optimisations.py
# What this file does in our project:
#   Provides a quick, read-only health and regression-check runner for the
#   AI Receipt optimisation features from the project root directory.
# What it is responsible for:
#   1. Reporting the active Python interpreter version.
#   2. Loading the local pairing config safely (printing only boolean flags,
#      never secret tokens) and checking `/api/me` device authentication.
#   3. Running the targeted unit-test suites in `tests/` covering dynamic
#      matching, shared reuse, auto-cache, compression, routing, and v4 flows.
#   4. Returning a non-zero exit code if any test suite is missing or fails.
# ==============================================================================

# Import subprocess to run each unittest suite in an isolated child process, and sys for Python version/exit code/sys.path.
import subprocess, sys
# Import Path to locate the `integration/` and `tests/` folders relative to this script.
from pathlib import Path
# Resolve the project root directory so imports and test discovery work reliably.
root=Path(__file__).resolve().parent
# Prepend `integration/` to `sys.path` so we can import the shared client helper module directly.
sys.path.insert(0,str(root/'integration'))
# Import config loader (`load`), authenticated HTTP helper (`request`), and client state folder (`HOME`).
from client import load, request, HOME

# Main diagnostic function that checks configuration, tests backend auth, and runs the optimisation test suites.
def main():
    # Print the short Python version string (e.g., 3.12.x) for environment verification.
    print('Python:',sys.version.split()[0])
    # Attempt to load local device pairing configuration and check backend connectivity without failing the whole script.
    try:
        # Load the local client configuration dictionary (contains server URL, token, and feature flags).
        cfg=load()
        # Print whether a pairing token is present as a boolean only (never prints the token value itself).
        print('Paired:',bool(cfg.get('token')))
        # Print each optimisation/policy toggle as a safe boolean status for quick troubleshooting.
        for k in ('cache_enabled','auto_cache','cache_policy_v2','matching_consent','auto_share_answers','legacy','routing_consent'):
            # Display the flag name and whether it evaluates to True or False.
            print(k,':',bool(cfg.get(k)))
        # Test live device authentication against `/api/me` using the loaded config.
        try:
            # Send an authenticated GET request to `/api/me` to confirm token validity and backend reachability.
            me=request('/api/me',config=cfg)
            # Report OK if the backend returned a JSON dictionary; otherwise flag an unexpected response.
            print('Device authentication:', 'OK' if isinstance(me,dict) else 'Unexpected response')
        # Catch HTTP/network errors during `/api/me` check without leaking credentials or aborting local unit tests.
        except Exception as e: print('Device authentication failed:',type(e).__name__,getattr(e,'code',''))
    # Catch missing or unreadable local pairing config so offline unit tests can still run.
    except Exception as e: print('Pairing configuration unavailable:',type(e).__name__)
    # Track the filenames of any missing or failing unit-test suites.
    failures=[]
    # Run each core optimisation test suite individually via `unittest discover`.
    for f in ('test_dynamic_matching.py','test_native_shared_reuse.py','test_auto_cache.py','test_hybrid_compression.py','test_model_selection.py','test_account_preferences.py','test_account_auto_reuse.py','test_v4.py'):
        # Check that the test file actually exists in `tests/` before attempting to execute it.
        if not (root/'tests'/f).is_file(): print('Missing:',f); failures.append(f); continue
        # Print a section banner flushed immediately so test output appears in order underneath it.
        print('\n===',f,'===',flush=True)
        # Execute the single test file using Python's built-in unittest runner from the project root.
        rc=subprocess.run([sys.executable,'-m','unittest','discover','-s','tests','-p',f],cwd=root).returncode
        # Record this test file as failed if unittest returned a non-zero exit code.
        if rc: failures.append(f)
    # Print a concise summary of any suites that failed or could not be found.
    print('\nFailed or unavailable suites:',', '.join(failures) or 'none')
    # Add an explicit caveat explaining that offline unit tests do not verify live IDE cancellation or real-world savings.
    print('These tests do not prove live Copilot cancellation or actual token savings.')
    # Print the location of the runtime cache debug log for deeper live capture inspection.
    print('Capture log:',HOME/'cache_debug.log')
    # Return True (exit code 1) if any suite failed, or False (exit code 0) if all passed.
    return bool(failures)
# Execute `main()` when invoked as a script and pass its boolean result as the process exit status.
if __name__=='__main__': sys.exit(main())

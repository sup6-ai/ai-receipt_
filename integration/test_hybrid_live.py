# ==============================================================================
# File: integration/test_hybrid_live.py
# What this file does in our project:
#   Provides a developer-only manual smoke test that exercises the live backend's
#   prompt compression endpoint (/api/compress) using sample prompts.
# What it is responsible for:
#   - Verifying that server compression consent is enabled in local config.
#   - Checking /api/health to confirm the Caveman compression engine is installed.
#   - Sending representative verbose/repetitive prompts to /api/compress and
#     printing token-estimate comparisons and latency without calling paid AI APIs.
# ==============================================================================

"""Developer-only smoke test of the actual running backend; no AI provider calls."""
# Import json for formatting diagnostic output and time for measuring request latency.
import json,time
# Import local config loader and authenticated HTTP request helper.
from client import load,request
# Import local heuristic token counter to compare estimated tokens before and after compression.
from analysis_rules import token_estimate

# Entry point for running the interactive/CLI compression smoke test.
def main():
    # Load the user's paired server URL, auth token, and consent flags from disk.
    cfg=load()
    # Abort early with instructions if server-side compression consent is not enabled.
    if not cfg.get('compression_consent'):
        # Exit immediately so we never send prompts to /api/compress without user consent.
        raise SystemExit('Enable server compression in AI Receipt Setup first.')
    # Query the backend health endpoint and inspect its compression readiness sub-object.
    health=request('/api/health',config=cfg,timeout=8).get('compression',{})
    # Print the server's reported compression configuration and status for inspection.
    print('Server:',json.dumps(health))
    # Stop if the Caveman compression dependency is not provisioned on the backend container.
    if not health.get('caveman_installed'):
        # Exit with guidance pointing to the provisioning instructions.
        raise SystemExit('Caveman is not ready. Follow the provisioning guide.')
    # Define five test prompts covering typos, filler words, safety negation, log spam, and mixed text+logs.
    prompts=[
        'can you pls help me understnd the meanig of the word python and explain in the simplest way possible',
        'brooooo please pls help me understand the defination of the coding laguage python code langauge',
        'Please do not delete the 23 records in production',
        'ERROR database connection refused\n'*80,
        'Please help me understand why the database connection keeps failing and explain how to solve it.\n'+'ERROR database connection refused\n'*80,
    ]
    # Iterate through each sample prompt to benchmark server compression output and latency.
    for p in prompts:
        # Record monotonic start timestamp before sending the compression request.
        t=time.monotonic()
        # POST the prompt and explicit consent flag to /api/compress with a 30-second timeout.
        result=request('/api/compress',{'prompt':p,'consent':True},cfg,timeout=30)
        # Extract the compressed prompt proposal returned by the backend.
        q=result['proposal']
        # Print truncated previews, engines used, status, before/after token estimates, and elapsed ms.
        print(json.dumps({'original':p if len(p)<300 else p[:200]+'… (preview)','proposal':q if len(q)<1000 else q[:1000]+'… (preview)','engines':result['engines'],'status':result['status'],'estimated_before':token_estimate(p),'estimated_after':token_estimate(q),'elapsed_ms':round((time.monotonic()-t)*1000)},ensure_ascii=False,indent=2))
    # Remind the developer to review semantic preservation and note that token estimates are local only.
    print('Review meaning and latency. Unchanged prompts are valid; these are not provider-reported savings.')

# Execute main() only when this smoke test script is run directly.
if __name__=='__main__':
    # Run the smoke test.
    main()

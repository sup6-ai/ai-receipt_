# Module-level docstring and CLI smoke-test runner: exercises the provisioned Caveman binary end-to-end against representative safe and compressible prompts.
"""Live smoke test; runs the actual downloaded binary, no AI provider calls."""
# Import json to format test result metrics and generate a structured JSON test payload.
import json
# Import subprocess to run the Caveman binary's `version` check directly.
import subprocess
# Import time for monotonic elapsed-duration measurements per test case.
import time
# Import the shared compressor instance and binary path from `hybrid_compression`.
from hybrid_compression import compressor, BINARY
# Import `token_estimate` to report estimated before/after token counts for each smoke case.
from analysis_rules import token_estimate

# Why we need it: Operators and CI need a deterministic end-to-end check verifying the provisioned Caveman binary, safety guards, and compression output without calling any AI provider.
# What it does: Verifies binary availability, runs six representative prompt categories through `compressor.compress`, prints JSON telemetry, and aborts on safety or compression regressions.
def main():
    # Abort early if the Caveman binary is missing or lacks executable permissions.
    if not compressor.status()['caveman_installed']:
        # Exit with a clear provisioning error message.
        raise SystemExit('Caveman not provisioned')
    # Verify the binary runs cleanly and responds to `version` within 15 seconds.
    subprocess.run([str(BINARY), 'version'], check=True, timeout=15)
    # Build an 80-line repeated log sample large enough to trigger repetition elision.
    logs = 'ERROR database connection refused\n' * 80
    # Define the suite of test prompts covering prose, logs, mixed text, fenced logs, JSON, and fenced Python code.
    prompts = [
               # Prose prompt that must remain completely untouched by Caveman.
               ('conversation', 'brooooo please pls help me understand the defination of the coding laguage python code langauge'),
               # Raw repeated log lines expected to compress via repetition elision.
               ('repeated_logs', logs),
               # Instruction prose followed by repeated logs; prose must remain intact while logs compress.
               ('mixed', 'Explain this error and suggest a fix.\n' + logs),
               # Markdown-fenced log block whose instruction header must stay intact.
               ('fenced', 'Explain this error.\n```log\n'+logs+'```'),
               # Pretty-printed JSON payload expected to compress via whitespace minification.
               ('json', json.dumps({'rows': [{'id': n, 'state': 'ready'} for n in range(20)]}, indent=4)),
               # Markdown-fenced Python code block that must remain completely untouched.
               ('code', '```python\n'+'print(1)\n'*80+'```')]
    # Execute each smoke test case in sequence and validate safety invariants.
    for name, p in prompts:
        # Record monotonic start timestamp before running compression.
        start=time.monotonic()
        # Run the hybrid compressor on the test prompt `p`.
        result=compressor.compress(p)
        # Extract the resulting proposal text for comparison and preview reporting.
        q=result['proposal']
        # Print a single-line JSON summary with status, active engines, token estimates, preview, and elapsed milliseconds.
        print(json.dumps({'test': name, 'status': result['status'], 'engines': result['engines'],
                          'estimated_before':token_estimate(p), 'estimated_after':token_estimate(q),
                          'preview':q[:500], 'elapsed_ms':round((time.monotonic()-start)*1000)},ensure_ascii=False))
        # Enforce safety invariant: plain conversational prose and fenced code must never be altered.
        if name in ('conversation','code') and q != p:
            # Fail immediately if prose or code was modified.
            raise SystemExit('Safety failure: original instruction/code changed')
        # Ensure repeated logs actually achieved verified compression rather than returning unchanged input.
        if name == 'repeated_logs' and q == p:
            # Fail with guidance to inspect the binary and provisioning state.
            raise SystemExit('Repeated-log smoke test failed: inspect binary and provisioning')
        # Enforce safety invariant: leading instruction text in mixed prompts must remain verbatim.
        if name == 'mixed' and not q.startswith('Explain this error and suggest a fix.\n'):
            # Fail immediately if the instruction prefix was altered.
            raise SystemExit('Safety failure: instruction changed')
    # Clarify in stdout that reported token figures come from local estimates rather than provider billing data.
    print('Live Caveman smoke tests completed; these are estimates, not provider usage.')
# Guard execution so importing this module does not run the live binary smoke tests automatically.
if __name__=='__main__':
    # Invoke the smoke test entry point when executed as a script.
    main()

"""Live smoke test; runs the actual downloaded binary, no AI provider calls."""
import json
import subprocess
import time
from hybrid_compression import compressor, BINARY
from analysis_rules import token_estimate

def main():
    if not compressor.status()['caveman_installed']:
        raise SystemExit('Caveman not provisioned')
    subprocess.run([str(BINARY), 'version'], check=True, timeout=15)
    logs = 'ERROR database connection refused\n' * 80
    prompts = [('conversation', 'brooooo please pls help me understand the defination of the coding laguage python code langauge'),
               ('repeated_logs', logs),
               ('mixed', 'Explain this error and suggest a fix.\n' + logs),
               ('fenced', 'Explain this error.\n```log\n'+logs+'```'),
               ('json', json.dumps({'rows': [{'id': n, 'state': 'ready'} for n in range(20)]}, indent=4)),
               ('code', '```python\n'+'print(1)\n'*80+'```')]
    for name, p in prompts:
        start=time.monotonic(); result=compressor.compress(p); q=result['proposal']
        print(json.dumps({'test': name, 'status': result['status'], 'engines': result['engines'],
                          'estimated_before':token_estimate(p), 'estimated_after':token_estimate(q),
                          'preview':q[:500], 'elapsed_ms':round((time.monotonic()-start)*1000)},ensure_ascii=False))
        if name in ('conversation','code') and q != p:
            raise SystemExit('Safety failure: original instruction/code changed')
        if name == 'repeated_logs' and q == p:
            raise SystemExit('Repeated-log smoke test failed: inspect binary and provisioning')
        if name == 'mixed' and not q.startswith('Explain this error and suggest a fix.\n'):
            raise SystemExit('Safety failure: instruction changed')
    print('Live Caveman smoke tests completed; these are estimates, not provider usage.')
if __name__=='__main__': main()

"""Developer-only test: real RouteLLM score + existing v3 selection and popup.
Copy into integration/ and run from the project root. No provider calls or DB writes.
All model availability, pricing, tiers and cutoffs below are TEST fixtures only.
"""
import json
import subprocess
import sys
from pathlib import Path
from hook import popup

MODELS = ['gpt-6-luna', 'gpt-6-sol', 'gpt-6.2-astra']
SERVER_TEST = r'''
import json, sys
from model_router import router
from model_selection import select_model
from optimisation import compare
from analysis_rules import token_estimate
from privacy import safe_routing_text

p = json.load(sys.stdin)
prompt, current = p['prompt'], p['model']
if not safe_routing_text(prompt):
    raise SystemExit('Use a short non-sensitive standalone prompt.')
router.load()
score = router.score(prompt)
if score is None:
    raise SystemExit('Router could not score this prompt. Check weights, memory and prompt length.')
# Test fixtures only: deliberately not production data or calibrated thresholds.
ids = ['gpt-6-luna', 'gpt-6-sol', 'gpt-6.2-astra']
models = {m: {'tier': t, 'billing': 'token', 'context_limit': 4096,
              'capabilities': ['text'], 'evaluation_id': 'test-only'}
          for m,t in zip(ids, ['small','moderate','strong'])}
conf = {'routing_enabled': True,
        'model_catalogue': {'test': models},
        'routing_policies': {'test': {'small_max': .3, 'moderate_max': .7,
                                      'evaluation_id': 'test-only', 'router_revision': router.revision}},
        'rates': {m: {'input': i, 'output': o}
                  for m,i,o in zip(ids, [.1,2.,8.], [.5,10.,40.])}}
meta = {'platform': 'test', 'model': current, 'routing_context_complete': True,
        'available_model_ids': ids}
route = select_model(meta, conf, score, router.revision)
items = []
if route:
    n = token_estimate(prompt)
    comparison = compare({'model':current,'input':n,'output':None},
                         {'model':route['model'],'input':n,'output':None}, conf)
    items.append({'kind':'model_switch',
                  'reason': f"TEST ONLY: real router score {score:.4f}; simulated availability, prices and thresholds. Suggested tier: {route['tier']}. No provider call or recorded savings.",
                  'comparison':comparison})
print(json.dumps({'score':score,'items':items}))
'''


def main():
    print('AI Receipt — developer popup test (no paid AI calls)')
    print('Model availability and pricing are simulated; RouteLLM inference is real.')
    for i,m in enumerate(MODELS,1):
        print(f'{i}. {m} ({["small", "moderate", "strong"][i-1]})')
    choice = input('Select current model [1/2/3, default 3]: ').strip() or '3'
    if choice not in ('1','2','3'):
        raise SystemExit('Choose 1, 2 or 3.')
    prompt = input('Enter a non-sensitive standalone prompt: ').strip()
    if not prompt:
        raise SystemExit('Enter a prompt.')
    print('Running RouteLLM inside Docker (loads an additional temporary model instance)...', flush=True)
    try:
        result = subprocess.run(['docker','compose','exec','-T','app','python','-c',SERVER_TEST],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps({'prompt':prompt,'model':MODELS[int(choice)-1]}),
                                text=True, encoding='utf-8', capture_output=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f'Docker test failed: {exc}')
    if result.returncode:
        print(result.stderr or result.stdout, file=sys.stderr)
        raise SystemExit('Test did not complete. Check Docker and router memory/health.')
    data = json.loads(result.stdout.strip().splitlines()[-1])
    print('Actual RouteLLM score:', data['score'])
    if not data['items']:
        print('No cheaper model qualifies under the test policy. No popup; try another simple prompt or higher current model.')
        return
    decision = popup(data['items'])
    print('Test popup decision:', decision['status'])
    print('No model was switched, no provider request was sent, and no receipt was recorded.')

if __name__ == '__main__':
    main()

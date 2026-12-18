# ==============================================================================
# File: integration/test_model_popup.py
# What this file does in our project:
#   Provides a developer-only end-to-end test for smart model routing + the
#   local recommendation popup UI, without calling paid AI providers or DB writes.
# What it is responsible for:
#   - Prompting the developer to pick a simulated current model and test prompt.
#   - Running real RouteLLM complexity scoring and v3 model selection inside the
#     Docker `app` container using simulated pricing/tier test fixtures.
#   - Displaying the actual local `hook.popup()` dialog if a cheaper tier qualifies.
# ==============================================================================

"""Developer-only test: real RouteLLM score + existing v3 selection and popup.
Copy into integration/ and run from the project root. No provider calls or DB writes.
All model availability, pricing, tiers and cutoffs below are TEST fixtures only.
"""
# Import json to serialize stdin/stdout payloads between host and Docker container.
import json
# Import subprocess to invoke `docker compose exec` on the running backend container.
import subprocess
# Import sys for printing Docker error streams to stderr.
import sys
# Import Path to resolve the repository root directory reliably from this file's location.
from pathlib import Path
# Import the real local popup UI function from hook.py to test user interaction.
from hook import popup

# Simulated model list representing small, moderate, and strong tiers for test selection.
MODELS = ['gpt-6-luna', 'gpt-6-sol', 'gpt-6.2-astra']
# Embedded Python snippet executed inside the Docker `app` container via `python -c`.
# Inside the container it checks prompt safety, runs `router.score()`, applies simulated
# v3 model-selection thresholds and pricing, and prints JSON containing `score` and `items`.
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


# Interactive CLI runner that feeds inputs to the Docker router and opens the popup on the host.
def main():
    # Print a banner clarifying that no paid AI calls are made during this test.
    print('AI Receipt — developer popup test (no paid AI calls)')
    # Explain that model catalog/pricing are test fixtures while RouteLLM scoring is real.
    print('Model availability and pricing are simulated; RouteLLM inference is real.')
    # Display numbered menu choices for the three simulated model tiers.
    for i,m in enumerate(MODELS,1):
        # Print each model name alongside its simulated tier label.
        print(f'{i}. {m} ({["small", "moderate", "strong"][i-1]})')
    # Ask the developer which simulated model is currently active, defaulting to strong ('3').
    choice = input('Select current model [1/2/3, default 3]: ').strip() or '3'
    # Validate the menu choice so indexing into MODELS cannot fail.
    if choice not in ('1','2','3'):
        # Exit immediately on invalid menu input.
        raise SystemExit('Choose 1, 2 or 3.')
    # Prompt the developer to enter a safe standalone test prompt.
    prompt = input('Enter a non-sensitive standalone prompt: ').strip()
    # Reject empty prompts before invoking Docker.
    if not prompt:
        # Exit early if nothing was entered.
        raise SystemExit('Enter a prompt.')
    # Flush stdout before the blocking Docker call so the user sees progress immediately.
    print('Running RouteLLM inside Docker (loads an additional temporary model instance)...', flush=True)
    # Run the embedded SERVER_TEST script inside the running `app` service container.
    try:
        # Execute `docker compose exec -T app python -c ...` from the project root with JSON on stdin.
        result = subprocess.run(['docker','compose','exec','-T','app','python','-c',SERVER_TEST],
                                cwd=Path(__file__).resolve().parent.parent,
                                input=json.dumps({'prompt':prompt,'model':MODELS[int(choice)-1]}),
                                text=True, encoding='utf-8', capture_output=True, timeout=180)
    # Handle missing Docker CLI or a 180-second execution timeout gracefully.
    except (OSError, subprocess.TimeoutExpired) as exc:
        # Report the failure reason and exit cleanly.
        raise SystemExit(f'Docker test failed: {exc}')
    # If the container command exited with a non-zero code, surface its error output and abort.
    if result.returncode:
        # Print stderr (or stdout if stderr is empty) to help diagnose container/router issues.
        print(result.stderr or result.stdout, file=sys.stderr)
        # Exit with an actionable message about Docker and router memory/health.
        raise SystemExit('Test did not complete. Check Docker and router memory/health.')
    # Parse the final JSON line printed by SERVER_TEST (ignoring any earlier library logs).
    data = json.loads(result.stdout.strip().splitlines()[-1])
    # Display the real RouteLLM complexity score computed by the container.
    print('Actual RouteLLM score:', data['score'])
    # If no cheaper model recommendation was produced, inform the user and skip the popup.
    if not data['items']:
        # Explain why no popup appeared (e.g., prompt was complex or already on smallest model).
        print('No cheaper model qualifies under the test policy. No popup; try another simple prompt or higher current model.')
        # Return without launching the GUI popup.
        return
    # Launch the real desktop popup UI showing the model-switch suggestion and cost comparison.
    decision = popup(data['items'])
    # Print the status chosen by the user in the popup (e.g., accepted or dismissed).
    print('Test popup decision:', decision['status'])
    # Reassure the developer that this dry-run test made no real changes or recordings.
    print('No model was switched, no provider request was sent, and no receipt was recorded.')

# Run main() only when executed directly as a script.
if __name__ == '__main__':
    # Start the interactive popup test.
    main()

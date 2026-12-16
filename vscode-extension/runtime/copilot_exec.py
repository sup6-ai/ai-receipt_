# ==============================================================================
# File: integration/copilot_exec.py
# Role in project: Optional standalone execution adapter for Microsoft Copilot SDK v2.
# Responsibilities:
#   1. Query the Copilot SDK provider catalogue and filter to explicitly enabled,
#      concrete models (excluding synthetic routing aliases like `auto` and `fusion`).
#   2. Run AI Receipt prompt analysis before sending, present any eligible
#      `model_switch` recommendation via the review popup, and record the decision.
#   3. Execute a single isolated, tool-free, non-persistent Copilot session using
#      either the user's chosen model or the manually accepted recommended model.
#   4. Provide an interactive CLI entrypoint (`main`) with hidden prompt input and
#      explicit allowance-consumption confirmation.
# ==============================================================================
"""Optional SDK-owned standalone execution, not a replacement for native VS Code Chat.
Only explicitly enabled models from the authenticated provider catalogue qualify.
Requires Microsoft Copilot SDK v2; no tools or automatic approval. One send only.
"""
# Import `asyncio` for async SDK calls, `getpass` for hidden prompt entry, and `uuid` for per-run session IDs.
import asyncio, getpass, uuid
# Import AI Receipt's local prompt analyser and finding-decision recorder from `sdk.py`.
from sdk import analyse_prompt, record_decision
# Import `load` to read the paired device configuration from `device.json`.
from client import load
# Import the compiled `SECRET` regex to block standalone execution on prompts containing credentials or emails.
from features import SECRET
# Import the desktop review dialog (`popup`) used to confirm or reject a model-switch suggestion.
from hook import popup

# Extract sorted, deduplicated model IDs that are explicitly enabled in the Copilot provider catalogue.
def enabled_ids(models):
    # Accumulate qualifying concrete model IDs before deduplicating and sorting.
    result=[]
    # Inspect every model object returned by `client.list_models()`.
    for m in models:
        # Safely read the nested `m.policy.state` attribute regardless of SDK wrapper structure.
        policy=getattr(m,'policy',None);state=getattr(policy,'state',None)
        # Unwrap Enum-like state objects via `.value` when present, otherwise keep `state` as-is.
        state=getattr(state,'value',state)
        # Read the model identifier string `m.id`.
        mid=getattr(m,'id',None)
        # Keep only valid string IDs whose policy is `'enabled'` and exclude automatic/meta routers (`auto`, `fusion`).
        if isinstance(mid,str) and state=='enabled' and mid not in ('auto','fusion'):
            # Record this explicitly enabled model ID.
            result.append(mid)
    # Return a deterministic sorted list of unique enabled model IDs.
    return sorted(set(result))

# Analyse a non-sensitive standalone prompt, optionally review a model switch, and execute one isolated Copilot turn.
async def execute(client, prompt, current, *, config, review=popup):
    # Reject prompts containing secrets or exceeding 12,000 characters so this adapter stays safe and bounded.
    if SECRET.search(prompt) or len(prompt)>12000:raise ValueError('Only non-sensitive standalone prompts are supported by this adapter')
    # Fetch the live list of explicitly enabled model IDs from the Copilot SDK client.
    available=enabled_ids(await client.list_models())
    # Refuse execution if the caller's `current` model is not explicitly enabled for this account.
    if current not in available:raise ValueError('The selected model is not explicitly enabled for your account')
    # Ask AI Receipt to analyse the prompt with full context and consent using a fresh UUID session ID.
    result,_=analyse_prompt(prompt,session=str(uuid.uuid4()),platform='copilot-sdk',model=current,available_models=available,complete_context=True,consent=True,config=config)
    # Filter findings to `model_switch` suggestions whose target model is currently available in `available`.
    candidates=[f for f in result.get('findings',[]) if f['kind']=='model_switch' and (f.get('comparison') or {}).get('after',{}).get('model') in available]
    # Default to keeping the user's originally selected model unless they manually accept a switch.
    selected=current
    # If at least one eligible model-switch finding was produced, ask the user to review the top candidate.
    if candidates:
        # Take the primary model-switch finding and open the review popup in model-execution mode.
        f=candidates[0];choice=review([f],currency=result.get('currency_inr'),execute_model=True)
        # Read the user's decision status (`accepted_manual`, `rejected`, or `expired`).
        status=choice.get('status')
        # Switch models only if the user explicitly clicked manual acceptance.
        if status=='accepted_manual':
            # Extract the recommended target model ID from the finding comparison payload.
            candidate=f['comparison']['after']['model']
            # Re-verify live catalogue availability right before creating the session so we never fall back silently.
            if candidate not in enabled_ids(await client.list_models()):raise RuntimeError('Recommended model no longer enabled; no request sent')
            # Commit to sending the standalone request with the accepted recommended model.
            selected=candidate
        # Report the normalized user decision back to the AI Receipt backend for audit/telemetry.
        record_decision([f['id']],status if status in ('accepted_manual','rejected','expired') else 'rejected',config)
    # Session selection is the provider operation; never retry with a second model on failure.
    # Import `PermissionDecisionReject` lazily so module import works even without the Copilot SDK installed.
    from copilot.rpc import PermissionDecisionReject
    # Open a single-turn, tool-free, non-persistent Copilot session that rejects any permission/tool request and disables autopilot continuation.
    async with await client.create_session(model=selected,tools={'available_tools':[]},permissions={'on_request':lambda *_:PermissionDecisionReject(feedback='Standalone text-only request; tools disabled')},state={'enable_cross_session_store':False,'infinite_sessions':{'enabled':False}},execution={'autopilot':{'continuation_enabled':False}}) as session:
        # Send the prompt once and await the single completion response.
        response=await session.send_and_wait(prompt)
    # Return the model that was actually requested and the SDK response object.
    return selected,response

# Interactive CLI entrypoint to pick an enabled model, enter a prompt safely, and run one Copilot SDK request.
async def main():
    # Import `CopilotClient` lazily so non-SDK callers can still import helpers from this module.
    from copilot import CopilotClient
    # Load the local AI Receipt device pairing configuration.
    config=load()
    # Connect to the Copilot SDK client in `'empty'` mode (no workspace tools/extensions loaded).
    async with CopilotClient(mode='empty') as client:
        # Query the provider for explicitly enabled models.
        models=enabled_ids(await client.list_models())
        # Abort cleanly if the user's Copilot plan exposes no explicitly enabled selectable models.
        if not models:raise SystemExit('No explicitly enabled models. Your plan may offer only automatic selection. No provider request sent.')
        # Print a 1-based numbered menu of all enabled models for selection.
        for i,m in enumerate(models,1):print(i,m)
        # Validate that the user enters an integer within the displayed model index range.
        try:
            # Read the model index from stdin and assert it lies between 1 and `len(models)`.
            n=int(input('Select current model number: '));assert 1<=n<=len(models)
        # Exit with a clean message if the user entered non-numeric or out-of-range input.
        except (ValueError,AssertionError):raise SystemExit('Invalid model selection')
        # Read the prompt without echoing it to the terminal.
        prompt=getpass.getpass('Non-sensitive standalone prompt (hidden): ')
        # Require explicit confirmation before sending a real provider request that may consume quota.
        if input('This sends one real request and may consume your allowance. Continue [y/N]? ').lower()!='y':return
        # Execute the analysis, optional model-switch review, and single Copilot SDK send.
        model,response=await execute(client,prompt,models[n-1],config=config)
        # Display which model was actually requested from the provider.
        print('Requested model:',model)
        # Print the returned text content if the SDK returned a response payload.
        if response:print(response.data.content)
        # Remind the user that real provider cost/usage requires independent telemetry rather than mere popup acceptance.
        print('Provider usage requires independently received telemetry. Acceptance is not proof of saved cost.')
# Run the async `main()` entrypoint when invoked directly as a script.
if __name__=='__main__':asyncio.run(main())

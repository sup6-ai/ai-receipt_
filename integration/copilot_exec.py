"""Optional SDK-owned standalone execution, not a replacement for native VS Code Chat.
Only explicitly enabled models from the authenticated provider catalogue qualify.
Requires Microsoft Copilot SDK v2; no tools or automatic approval. One send only.
"""
import asyncio, getpass, uuid
from sdk import analyse_prompt, record_decision
from client import load
from features import SECRET
from hook import popup

def enabled_ids(models):
    result=[]
    for m in models:
        policy=getattr(m,'policy',None);state=getattr(policy,'state',None)
        state=getattr(state,'value',state)
        mid=getattr(m,'id',None)
        if isinstance(mid,str) and state=='enabled' and mid not in ('auto','fusion'):
            result.append(mid)
    return sorted(set(result))

async def execute(client, prompt, current, *, config, review=popup):
    if SECRET.search(prompt) or len(prompt)>12000:raise ValueError('Only non-sensitive standalone prompts are supported by this adapter')
    available=enabled_ids(await client.list_models())
    if current not in available:raise ValueError('The selected model is not explicitly enabled for your account')
    result,_=analyse_prompt(prompt,session=str(uuid.uuid4()),platform='copilot-sdk',model=current,available_models=available,complete_context=True,consent=True,config=config)
    candidates=[f for f in result.get('findings',[]) if f['kind']=='model_switch' and (f.get('comparison') or {}).get('after',{}).get('model') in available]
    selected=current
    if candidates:
        f=candidates[0];choice=review([f],currency=result.get('currency_inr'),execute_model=True)
        status=choice.get('status')
        if status=='accepted_manual':
            candidate=f['comparison']['after']['model']
            if candidate not in enabled_ids(await client.list_models()):raise RuntimeError('Recommended model no longer enabled; no request sent')
            selected=candidate
        record_decision([f['id']],status if status in ('accepted_manual','rejected','expired') else 'rejected',config)
    # Session selection is the provider operation; never retry with a second model on failure.
    from copilot.rpc import PermissionDecisionReject
    async with await client.create_session(model=selected,tools={'available_tools':[]},permissions={'on_request':lambda *_:PermissionDecisionReject(feedback='Standalone text-only request; tools disabled')},state={'enable_cross_session_store':False,'infinite_sessions':{'enabled':False}},execution={'autopilot':{'continuation_enabled':False}}) as session:
        response=await session.send_and_wait(prompt)
    return selected,response

async def main():
    from copilot import CopilotClient
    config=load()
    async with CopilotClient(mode='empty') as client:
        models=enabled_ids(await client.list_models())
        if not models:raise SystemExit('No explicitly enabled models. Your plan may offer only automatic selection. No provider request sent.')
        for i,m in enumerate(models,1):print(i,m)
        try:
            n=int(input('Select current model number: '));assert 1<=n<=len(models)
        except (ValueError,AssertionError):raise SystemExit('Invalid model selection')
        prompt=getpass.getpass('Non-sensitive standalone prompt (hidden): ')
        if input('This sends one real request and may consume your allowance. Continue [y/N]? ').lower()!='y':return
        model,response=await execute(client,prompt,models[n-1],config=config)
        print('Requested model:',model)
        if response:print(response.data.content)
        print('Provider usage requires independently received telemetry. Acceptance is not proof of saved cost.')
if __name__=='__main__':asyncio.run(main())

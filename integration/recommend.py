"""Explicit, standalone model recommendation before sending to any existing AI tool.
No provider calls; use only model IDs you can actually select in that tool.
"""
import argparse, getpass, uuid
from sdk import analyse_prompt, record_decision
from hook import popup
from client import load

def main():
    p=argparse.ArgumentParser();p.add_argument('--platform',required=True);p.add_argument('--model',required=True);p.add_argument('--available',nargs='+',required=True);p.add_argument('--terminal',action='store_true');a=p.parse_args()
    if a.model not in a.available:p.error('Current model must be among the confirmed available models')
    print('Use only a standalone prompt, with no hidden instructions, attachments or conversation dependencies. Non-sensitive text may be sent to the AI Receipt server for transient routing if consent is enabled.')
    prompt=getpass.getpass('Standalone prompt (not echoed): ')
    if input('Send this standalone prompt for routing? [y/N] ').lower()!='y':return
    result,proposal=analyse_prompt(prompt,session=str(uuid.uuid4()),platform=a.platform,model=a.model,available_models=a.available,complete_context=True,consent=True)
    items=result.get('findings',[])
    switches=[f for f in items if f['kind']=='model_switch']
    if not switches:
        print('No qualified model recommendation; retain your current model. Check router readiness, catalogue, policy, consent and context.')
        return
    if a.terminal:
        f=switches[0];c=f['comparison'];b=c['before'];n=c['after'];print(f"{b['model']} -> {n['model']}; estimated prompt input cost USD {b['usd']:.6f} -> {n['usd']:.6f}; potential reduction {c['potential_cost_percent']}%. Output cost unknown.")
        choice={'kind':'model_switch','status':'accepted_manual' if input('Select recommended model manually? [y/N] ').lower()=='y' else 'rejected'}
    else:choice=popup(switches,currency=result.get('currency_inr'))
    record_decision([f['id'] for f in switches],choice['status'])
    if choice['status']=='accepted_manual':print('Change the model in your AI tool and submit the original prompt. No model was switched by this command.')
if __name__=='__main__':main()

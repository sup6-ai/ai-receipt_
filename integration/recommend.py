# ==============================================================================
# File: integration/recommend.py
# What this file does in our project:
#   Provides an explicit, pre-flight CLI tool that asks the AI Receipt backend
#   whether a cheaper or better-suited model is available for a standalone
#   prompt before the developer submits that prompt to their AI tool.
# What it is responsible for:
#   1. Validating the platform name, current model, and user-confirmed available
#      model IDs from the command line.
#   2. Reading a standalone prompt privately (without echoing it) and asking for
#      explicit consent before sending it for transient routing analysis.
#   3. Presenting any model-switch recommendation either in the terminal or via
#      the GUI popup, and recording the user's manual accept/reject decision.
# ==============================================================================

"""Explicit, standalone model recommendation before sending to any existing AI tool.
No provider calls; use only model IDs you can actually select in that tool.
"""
# Standard-library modules: argparse parses CLI flags, getpass hides typed prompts,
# and uuid generates a unique per-run session identifier for analysis.
import argparse, getpass, uuid
# Import SDK helpers to run prompt analysis and log the user's decision on findings.
from sdk import analyse_prompt, record_decision
# Import the GUI popup helper used when --terminal mode is not selected.
from hook import popup
# Import the client configuration loader module helper for local pairing/config state.
from client import load

# Entry point for the standalone pre-flight model recommendation CLI workflow.
def main():
    # Build the CLI parser, register required platform/model/available flags plus
    # an optional --terminal flag, and parse sys.argv into namespace `a`.
    p=argparse.ArgumentParser();p.add_argument('--platform',required=True);p.add_argument('--model',required=True);p.add_argument('--available',nargs='+',required=True);p.add_argument('--terminal',action='store_true');a=p.parse_args()
    # Abort early with a CLI error if the current model is not in the confirmed available list.
    if a.model not in a.available:p.error('Current model must be among the confirmed available models')
    # Remind the user about standalone-prompt requirements and transient routing privacy.
    print('Use only a standalone prompt, with no hidden instructions, attachments or conversation dependencies. Non-sensitive text may be sent to the AI Receipt server for transient routing if consent is enabled.')
    # Read the prompt securely from stdin without echoing characters on screen.
    prompt=getpass.getpass('Standalone prompt (not echoed): ')
    # Require explicit 'y' confirmation before transmitting the prompt for routing analysis; exit otherwise.
    if input('Send this standalone prompt for routing? [y/N] ').lower()!='y':return
    # Call the SDK to analyze the prompt with complete_context and consent enabled for a fresh UUID session.
    result,proposal=analyse_prompt(prompt,session=str(uuid.uuid4()),platform=a.platform,model=a.model,available_models=a.available,complete_context=True,consent=True)
    # Extract the list of findings returned by the analysis endpoint (defaulting to empty).
    items=result.get('findings',[])
    # Filter findings to only keep model-switch recommendations.
    switches=[f for f in items if f['kind']=='model_switch']
    # If no model-switch finding qualified, inform the user and exit without recording a choice.
    if not switches:
        # Explain why no switch is suggested and which prerequisites to verify.
        print('No qualified model recommendation; retain your current model. Check router readiness, catalogue, policy, consent and context.')
        # Return early since there is no switch recommendation to act upon.
        return
    # Handle terminal-only interaction when the user passed --terminal.
    if a.terminal:
        # Unpack the primary switch finding and its before/after cost comparison, then print the cost summary.
        f=switches[0];c=f['comparison'];b=c['before'];n=c['after'];print(f"{b['model']} -> {n['model']}; estimated prompt input cost USD {b['usd']:.6f} -> {n['usd']:.6f}; potential reduction {c['potential_cost_percent']}%. Output cost unknown.")
        # Ask the user in the terminal whether they will manually switch models, and store the decision dict.
        choice={'kind':'model_switch','status':'accepted_manual' if input('Select recommended model manually? [y/N] ').lower()=='y' else 'rejected'}
    # Otherwise, launch the graphical popup dialog (passing INR currency info if available) to get the user's choice.
    else:choice=popup(switches,currency=result.get('currency_inr'))
    # Send the recorded accept/reject decision for all switch finding IDs back to the server.
    record_decision([f['id'] for f in switches],choice['status'])
    # Remind the user to switch the model themselves in their AI tool if they accepted manually.
    if choice['status']=='accepted_manual':print('Change the model in your AI tool and submit the original prompt. No model was switched by this command.')
# Standard Python script guard so main() only runs when executed directly, not when imported.
if __name__=='__main__':main()

"""One-time upgrade of an existing dedicated AI Receipt workspace hook file."""
import argparse, json
from pathlib import Path
from install_hooks import install


def repair(workspace, mode=None):
    workspace=Path(workspace).resolve()
    if not workspace.is_dir():
        raise ValueError('Choose the actual developer workspace folder')
    path=workspace/'.github'/'hooks'/'ai-receipt.json'
    if mode is None:
        if not path.exists():
            return None  # First-time installation is still performed by the extension.
        existing=json.loads(path.read_text(encoding='utf-8-sig'))
        events=existing.get('hooks') or {}
        if 'UserPromptSubmit' in events or 'Stop' in events:
            mode='legacy'
        elif 'userPromptTransformed' in events:
            mode='transform'
        else:
            mode='observe'
    return install(workspace, legacy=mode=='legacy', transform=mode=='transform', explicit_mode=True, replace=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('workspace',nargs='?',default='.')
    parser.add_argument('--mode',choices=['legacy','transform','observe'],help='Override only if this is the actual harness already used in VS Code.')
    args=parser.parse_args()
    path=repair(args.workspace,args.mode)
    if path:
        print('Updated AI Receipt hooks:',path)
        print('Existing hook configuration backed up if it changed. Other hooks untouched.')
    else:
        print('No existing AI Receipt workspace hook. For a new workspace, use the existing dashboard/extension connection flow.')

"""Run at deployment, not on developer devices. Require an immutable HF commit."""
import argparse, re
from pathlib import Path
from huggingface_hub import snapshot_download

def main():
    p=argparse.ArgumentParser();p.add_argument('--revision',required=True);p.add_argument('--output',required=True);p.add_argument('--embedding',action='store_true');a=p.parse_args()
    if not re.fullmatch(r'[a-f0-9]{40}',a.revision): p.error('Provide the verified 40-character checkpoint commit SHA')
    target=Path(a.output);target.mkdir(parents=True,exist_ok=True)
    snapshot_download(repo_id='sentence-transformers/all-MiniLM-L6-v2' if a.embedding else 'routellm/bert_gpt4_augmented', revision=a.revision, local_dir=target, allow_patterns=['*.json','*.txt','*.safetensors','*.model','LICENSE'])
    if not list(target.glob('*.safetensors')): raise RuntimeError('No safetensors weights; do not load untrusted pickle weights')
    (target/'AI_RECEIPT_REVISION').write_text(a.revision+'\n')
if __name__=='__main__':main()

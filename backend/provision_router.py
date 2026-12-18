# Module-level docstring stating that router/embedding checkpoints must be provisioned at deployment from an immutable Hugging Face commit SHA.
"""Run at deployment, not on developer devices. Require an immutable HF commit."""
# Import standard-library CLI parsing (`argparse`) and regex validation (`re`).
import argparse, re
# Import `Path` for target directory creation, `.safetensors` checks, and revision stamp writing.
from pathlib import Path
# Import `snapshot_download` from `huggingface_hub` to fetch pinned model artifacts cleanly.
from huggingface_hub import snapshot_download

# Why we need it: Deployment provisioning must fetch only verified immutable model revisions and refuse pickle-only weights to prevent arbitrary code execution.
# What it does: Validates the 40-char commit SHA, downloads router or embedding files (`*.safetensors` required), and records `AI_RECEIPT_REVISION`.
def main():
    # Initialize the CLI argument parser.
    p=argparse.ArgumentParser()
    # Require the immutable 40-character hexadecimal Hugging Face commit SHA.
    p.add_argument('--revision',required=True)
    # Require the local output directory where model artifacts will be stored.
    p.add_argument('--output',required=True)
    # Add an optional flag to provision the embedding model instead of the default router classifier model.
    p.add_argument('--embedding',action='store_true')
    # Parse command-line arguments into `a`.
    a=p.parse_args()
    # Reject branch names, tags, or truncated hashes by requiring a full 40-character lowercase hex SHA.
    if not re.fullmatch(r'[a-f0-9]{40}',a.revision):
        # Exit with an argument error explaining that an immutable 40-character commit SHA is mandatory.
        p.error('Provide the verified 40-character checkpoint commit SHA')
    # Convert the output path string to a `Path` object.
    target=Path(a.output)
    # Create the destination directory (and any missing parents) if it does not yet exist.
    target.mkdir(parents=True,exist_ok=True)
    # Download the pinned Hugging Face snapshot, restricting files to safe config/text/safetensors/tokenizer/license patterns.
    snapshot_download(repo_id='sentence-transformers/all-MiniLM-L6-v2' if a.embedding else 'routellm/bert_gpt4_augmented', revision=a.revision, local_dir=target, allow_patterns=['*.json','*.txt','*.safetensors','*.model','LICENSE'])
    # Ensure at least one `.safetensors` weight file was fetched rather than falling back to unsafe pickle weights.
    if not list(target.glob('*.safetensors')):
        # Abort provisioning if no safetensors weights are present.
        raise RuntimeError('No safetensors weights; do not load untrusted pickle weights')
    # Persist the verified commit SHA into `AI_RECEIPT_REVISION` for runtime provenance tracking.
    (target/'AI_RECEIPT_REVISION').write_text(a.revision+'\n')
# Run the provisioning entrypoint only when executed directly as a script.
if __name__=='__main__':
    # Invoke `main()` to download and stamp the pinned model revision.
    main()

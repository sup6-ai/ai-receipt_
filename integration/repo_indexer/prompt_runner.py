# ==============================================================================
# File: integration/repo_indexer/prompt_runner.py
# What this file does in our project:
#   Provides a command-line runner that indexes the repository on demand and
#   augments a user's prompt with the most relevant code context chunks.
# What it is responsible for:
#   Parsing CLI arguments (prompt text, repo path, top-k hits, and character
#   budget), invoking `OnPromptRepoIndexer`, and printing the enriched prompt.
# ==============================================================================

# Standard library CLI argument parser for accepting prompt text and tuning flags.
import argparse
# Path helper used to compute the default repository root relative to this file.
from pathlib import Path
# Import the on-prompt indexer wrapper that syncs the index and retrieves context.
from indexer.engine import OnPromptRepoIndexer


# Entry-point function that parses command-line options, runs on-demand indexing,
# and prints the context-augmented prompt to standard output.
def main() -> None:
    # Create an ArgumentParser instance with a short description for `--help`.
    parser = argparse.ArgumentParser(
        description="Run repo indexing and build context only when a prompt is given"
    )
    # Require the user's prompt string as a positional CLI argument.
    parser.add_argument("prompt", help="Your prompt text")
    # Optional `--repo` flag defaulting to three parent directories above this script.
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parents[3]),
        help="Target repository path (defaults to AIReceipt root)",
    )
    # Optional `--top-k` flag controlling how many matching chunks are included.
    parser.add_argument("--top-k", type=int, default=3)
    # Optional `--max-chars` flag capping the total context size in characters.
    parser.add_argument("--max-chars", type=int, default=3000)
    # Parse all command-line arguments supplied by the caller.
    args = parser.parse_args()

    # Instantiate `OnPromptRepoIndexer` with `min_sync_interval=0.0` so each CLI run always syncs fresh changes.
    indexer = OnPromptRepoIndexer(repo_root=args.repo, min_sync_interval=0.0)
    # Build the final prompt containing the retrieved repository context and the user's prompt.
    enriched = indexer.build_prompt(
        prompt=args.prompt, top_k=args.top_k, max_chars=args.max_chars
    )
    # Output the enriched prompt so callers or shell pipelines can consume it.
    print(enriched)


# Execute `main()` only when this script is invoked directly rather than imported.
if __name__ == "__main__":
    # Launch the CLI runner.
    main()
# ==============================================================================
# File: integration/review_repo.py
# What this file does in our project:
#   Interactive CLI script that generates local repository navigation hints
#   for a developer's question without sending any request to an LLM provider.
# What it is responsible for:
#   1. Verifying that the local CLI device is actively paired with `/api/me`.
#   2. Asking the user's explicit permission before indexing tracked Git files
#      under the chosen workspace directory.
#   3. Calling `workspace_context.propose` to build compact file/symbol hints
#      and reporting the estimated token overhead for manual review.
# ==============================================================================

"""Print local Git workspace navigation suggestions for manual review."""

# Path converts the CLI workspace argument into a validated filesystem path.
from pathlib import Path
# argparse parses the workspace command-line argument and prints help text.
import argparse
# load reads local device credentials; request queries the AI Receipt backend API.
from client import load, request
# propose generates local repository-navigation context snippets for a prompt.
from workspace_context import propose
# token_estimate approximates token counts so we can show how much context was added.
from analysis_rules import token_estimate


# Entry point for the interactive local repository review command.
def main():
    # Initialize the CLI parser using the module docstring as its description.
    parser = argparse.ArgumentParser(description=__doc__)
    # Require a single positional `workspace` argument converted into a Path object.
    parser.add_argument("workspace", type=Path)
    # Parse command-line arguments from sys.argv.
    args = parser.parse_args()
    # Resolve the workspace path strictly so execution fails immediately if the path does not exist.
    root = args.workspace.resolve(strict=True)
    # Load the local device pairing configuration (server URL, token, user info).
    cfg = load()
    # Query `/api/me` to confirm the stored device token is valid and active.
    user = request("/api/me", config=cfg)
    # Verify this session is a paired device session matching the locally stored user ID.
    if user["session_kind"] != "device" or user["id"] != cfg["user"]["id"]:
        # Stop cleanly with an actionable message if the device is not paired properly.
        raise SystemExit("Connect your device first.")
    # Ask for explicit interactive confirmation before scanning/indexing files under `root`.
    if (
        input(f"Index tracked files locally under {root}? [y/N] ").strip().lower()
        != "y"
    ):
        # Exit quietly if the user declines local indexing.
        return
    # Prompt the user for a repository question mentioning a relevant file, class, or function.
    prompt = input("Repository question (include file, class or function): ")
    # Generate local navigation context by merging repo_index=True into a copy of the config.
    text = propose(cfg | {"repo_index": True}, {"cwd": str(root)}, prompt)
    # Abort with a helpful message if no matching tracked symbols were discovered.
    if not text:
        # Exit and prompt the user to verify their Git directory and query terms.
        raise SystemExit(
            "No suitable tracked symbols found. Check your Git folder and question."
        )
    # Print the generated workspace navigation suggestions to stdout for manual inspection.
    print(text)
    # Display the estimated additional token cost introduced by the navigation context.
    print("Estimated added tokens", token_estimate(text) - token_estimate(prompt))
    # Clarify that the output is purely local and no external AI provider was called.
    print("Review the paths before copying. No provider request was sent.")


# Standard script entry guard so main() runs only when executed directly.
if __name__ == "__main__":
    # Invoke the CLI entry point.
    main()

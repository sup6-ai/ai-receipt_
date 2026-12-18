"""Print local Git workspace navigation suggestions for manual review."""

from pathlib import Path
import argparse
from client import load, request
from workspace_context import propose
from analysis_rules import token_estimate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    root = args.workspace.resolve(strict=True)
    cfg = load()
    user = request("/api/me", config=cfg)
    if user["session_kind"] != "device" or user["id"] != cfg["user"]["id"]:
        raise SystemExit("Connect your device first.")
    if (
        input(f"Index tracked files locally under {root}? [y/N] ").strip().lower()
        != "y"
    ):
        return
    prompt = input("Repository question (include file, class or function): ")
    text = propose(cfg | {"repo_index": True}, {"cwd": str(root)}, prompt)
    if not text:
        raise SystemExit(
            "No suitable tracked symbols found. Check your Git folder and question."
        )
    print(text)
    print("Estimated added tokens", token_estimate(text) - token_estimate(prompt))
    print("Review the paths before copying. No provider request was sent.")


if __name__ == "__main__":
    main()

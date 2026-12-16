import argparse
from pathlib import Path
from indexer.engine import OnPromptRepoIndexer


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run repo indexing and build context only when a prompt is given"
    )
    parser.add_argument("prompt", help="Your prompt text")
    parser.add_argument(
        "--repo",
        default=str(Path(__file__).resolve().parents[3]),
        help="Target repository path (defaults to AIReceipt root)",
    )
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--max-chars", type=int, default=3000)
    args = parser.parse_args()

    indexer = OnPromptRepoIndexer(repo_root=args.repo, min_sync_interval=0.0)
    enriched = indexer.build_prompt(
        prompt=args.prompt, top_k=args.top_k, max_chars=args.max_chars
    )
    print(enriched)


if __name__ == "__main__":
    main()
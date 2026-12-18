"""Interactive SDK example. One paid request at most per run."""

import argparse, os, uuid
from sdk import execute
from provider_adapter import chat_completions


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--platform", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--available", action="append", default=[])
    p.add_argument("--reuse-context")
    a = p.parse_args()
    prompt = input("Standalone prompt (no secrets): ")
    if not prompt.strip():
        return

    def approve(f, proposal):
        print(f["kind"], f["comparison"]["after"]["model"])
        if proposal != prompt:
            print("Proposed input", proposal)
        return input("Apply this change? [y/N] ").strip().lower() == "y"

    def review_answer(answer):
        print("Approved answer for review", answer)
        return (
            input("Reuse this answer instead of calling the provider? [y/N] ")
            .strip()
            .lower()
            == "y"
        )

    def call(*, model, prompt):
        adapter = chat_completions(
            os.environ["AI_PROVIDER_ENDPOINT"], os.environ["AI_PROVIDER_KEY"]
        )
        if (
            input("Send one potentially billable request using " + model + "? [y/N] ")
            .strip()
            .lower()
            != "y"
        ):
            raise SystemExit("Cancelled")
        return adapter(model=model, prompt=prompt)

    result = execute(
        prompt,
        provider=call,
        platform=a.platform,
        model=a.model,
        available_models=[a.model, *a.available],
        session=str(uuid.uuid4()),
        approve=approve,
        review_answer=review_answer,
        complete_context=True,
        allow_reuse=bool(a.reuse_context),
        context=a.reuse_context,
    )
    print("Provider called", result["provider_called"])
    print(result["answer"])
    if result.get("recording_error"):
        print("Receipt could not be recorded. Do not repeat the paid call.")
    elif result.get("receipt"):
        print("Receipt", result["receipt"]["id"])


if __name__ == "__main__":
    main()

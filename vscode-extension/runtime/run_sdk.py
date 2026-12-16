# ==============================================================================
# File: integration/run_sdk.py
# What this file does in our project:
#   Interactive reference CLI demonstrating end-to-end use of `sdk.execute`
#   with human-in-the-loop approval gates and at most one paid provider call.
# What it is responsible for:
#   1. Collecting platform, model, available models, and optional reuse context
#      from command-line flags plus a standalone prompt from stdin.
#   2. Providing three interactive callbacks to `sdk.execute`: approving prompt
#      compression/model switches, reviewing cached team answers, and confirming
#      before issuing a billable provider API call.
#   3. Printing the final answer, whether the provider was called, and the
#      recorded receipt ID (or warning not to retry on recording failure).
# ==============================================================================

"""Interactive SDK example. One paid request at most per run."""

# Standard-library imports: argparse for CLI flags, os for provider env vars, uuid for session IDs.
import argparse, os, uuid
# Import the high-level SDK orchestrator that handles reuse, analysis, provider call, and receipting.
from sdk import execute
# Import the OpenAI-compatible chat-completions adapter factory for calling the user's provider.
from provider_adapter import chat_completions


# Main interactive CLI driver demonstrating safe, receipted SDK execution.
def main():
    # Create the CLI argument parser using the module docstring as its description.
    p = argparse.ArgumentParser(description=__doc__)
    # Require the target platform identifier (e.g., openai, anthropic, copilot).
    p.add_argument("--platform", required=True)
    # Require the currently selected model ID.
    p.add_argument("--model", required=True)
    # Allow repeating --available to list additional selectable models on that platform.
    p.add_argument("--available", action="append", default=[])
    # Accept an optional context key to enable team answer reuse lookup.
    p.add_argument("--reuse-context")
    # Parse all CLI options into namespace `a`.
    a = p.parse_args()
    # Read a standalone prompt from the terminal (explicitly warning against secrets).
    prompt = input("Standalone prompt (no secrets): ")
    # Exit silently if the user entered an empty or whitespace-only prompt.
    if not prompt.strip():
        # Nothing to analyze or send, so return early.
        return

    # Interactive callback invoked by sdk.execute when a finding proposes a switch or shorter prompt.
    def approve(f, proposal):
        # Display the finding category and the suggested target model.
        print(f["kind"], f["comparison"]["after"]["model"])
        # If the proposal rewrites the prompt text (compression), show the proposed version for review.
        if proposal != prompt:
            # Print the compressed prompt text so the user can verify meaning is preserved.
            print("Proposed input", proposal)
        # Return True only if the user explicitly confirms applying the recommendation.
        return input("Apply this change? [y/N] ").strip().lower() == "y"

    # Interactive callback invoked when sdk.execute finds a candidate reusable team answer.
    def review_answer(answer):
        # Show the previously approved answer to the user before reusing it.
        print("Approved answer for review", answer)
        # Return True only if the user agrees to reuse this answer instead of calling the provider.
        return (
            input("Reuse this answer instead of calling the provider? [y/N] ")
            .strip()
            .lower()
            == "y"
        )

    # Provider callback passed to sdk.execute; executes at most one confirmed HTTP provider call.
    def call(*, model, prompt):
        # Construct the provider adapter from the user's configured endpoint and API key env vars.
        adapter = chat_completions(
            os.environ["AI_PROVIDER_ENDPOINT"], os.environ["AI_PROVIDER_KEY"]
        )
        # Ask for final confirmation before sending a potentially billable API request.
        if (
            input("Send one potentially billable request using " + model + "? [y/N] ")
            .strip()
            .lower()
            != "y"
        ):
            # Abort execution cleanly if the user cancels at the billable-call gate.
            raise SystemExit("Cancelled")
        # Forward the approved model and prompt to the provider adapter and return its normalized response.
        return adapter(model=model, prompt=prompt)

    # Run the full SDK pipeline: optional reuse check, prompt analysis, user approval, provider call, and receipting.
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
    # Report whether an external provider API request was actually executed.
    print("Provider called", result["provider_called"])
    # Output the final answer text (either from team reuse or the provider response).
    print(result["answer"])
    # Warn the user not to re-run the paid call if telemetry/receipt recording failed after inference.
    if result.get("recording_error"):
        # Print the safety warning so the user does not incur duplicate charges.
        print("Receipt could not be recorded. Do not repeat the paid call.")
    # Otherwise, if a receipt object was returned, print its server-assigned receipt ID.
    elif result.get("receipt"):
        # Display the recorded receipt identifier for auditing/dashboard lookup.
        print("Receipt", result["receipt"]["id"])


# Standard Python entry guard so main() runs only when executed directly.
if __name__ == "__main__":
    # Launch the interactive SDK example CLI.
    main()

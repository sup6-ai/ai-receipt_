# ==============================================================================
# File: tests/test_execution_choices.py
# What this file does in our project:
#   This file contains unit tests for the integration SDK's interactive
#   execution flow (`sdk.execute`), specifically testing how user approval
#   choices control prompt compression and model routing before calling an LLM.
# What it is responsible for:
#   It verifies that when the SDK proposes a finding (`prompt_compression` or
#   `model_switch`), the provider function is called with the expected model
#   and prompt text based on whether the user accepts or rejects the proposal,
#   and that the resulting retry receipt records the accepted finding ID (or
#   None when rejected) even if optional backend telemetry calls time out.
# ==============================================================================

# Import sys for adjusting module search paths and unittest for test execution.
import sys, unittest
# Import Path to compute the path to the integration/ directory cleanly across platforms.
from pathlib import Path
# Import patch from unittest.mock to stub out prompt analysis and network requests.
from unittest.mock import patch

# Add integration/ to sys.path so the local sdk module can be imported directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))
# Import the integration SDK module whose execute() function is under test.
import sdk


# Test suite covering user-approval execution choices in sdk.execute.
class Choices(unittest.TestCase):
    # Verify that explicit approval or rejection cleanly selects the prompt text, target model, and retry receipt finding_id.
    def test_explicit_approval(self):
        # Loop over three scenarios: accepted compression, accepted model switch, and rejected model switch.
        for kind, accepted, actual, text in [
            ("prompt_compression", True, "original", "short"),
            ("model_switch", True, "candidate", "long input"),
            ("model_switch", False, "original", "long input"),
        ]:
            # Determine what model the mock finding should propose: "candidate" for model_switch, otherwise keep "original".
            suggested = "candidate" if kind == "model_switch" else "original"
            # Build a minimal synthetic finding item matching the structure returned by the backend /api/analyse endpoint.
            item = {
                "id": "one",
                "kind": kind,
                "comparison": {"after": {"model": suggested}},
            }
            # Track every invocation's keyword arguments sent to our fake provider so we can assert the exact call later.
            calls = []

            # Define a fake LLM provider callback that records the call arguments and returns a fixed completion payload.
            def provider(**kwargs):
                # Save the model and prompt arguments passed by sdk.execute.
                calls.append(kwargs)
                # Return a synthetic provider response dictionary with token counts and the expected answer.
                return dict(
                    request_id="id",
                    model=actual,
                    answer="text",
                    input_tokens=2,
                    output_tokens=1,
                )

            # Stub analyse_prompt to return our synthetic finding + compressed text, and make sdk.request raise TimeoutError to prove graceful fallback.
            with (
                # Mock sdk.analyse_prompt so no real backend analysis call is needed.
                patch.object(
                    sdk, "analyse_prompt", return_value=({"findings": [item]}, "short")
                ),
                # Mock sdk.request to time out so we confirm telemetry/decision upload failures do not break provider execution.
                patch.object(sdk, "request", side_effect=TimeoutError),
            ):
                # Execute the SDK pipeline with explicit user approval controlled by our loop's `accepted` flag.
                result = sdk.execute(
                    "long input",
                    provider=provider,
                    platform="custom",
                    session="s",
                    config={"url": "fixture"},
                    model="original",
                    available_models=["original", "candidate"],
                    approve=lambda *_: accepted,
                )
                # Verify the provider was called exactly once with the expected model ("original" vs "candidate") and prompt ("long input" vs "short").
                self.assertEqual(calls, [{"model": actual, "prompt": text}])
                # Verify sdk.execute returns the provider's answer unchanged.
                self.assertEqual(result["answer"], "text")
                # Verify the retry receipt records finding_id="one" when approved, or None when the user declined.
                self.assertEqual(
                    result["retry_receipt"]["finding_id"], "one" if accepted else None
                )

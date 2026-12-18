import sys, unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "integration"))
import sdk


class Choices(unittest.TestCase):
    def test_explicit_approval(self):
        for kind, accepted, actual, text in [
            ("prompt_compression", True, "original", "short"),
            ("model_switch", True, "candidate", "long input"),
            ("model_switch", False, "original", "long input"),
        ]:
            suggested = "candidate" if kind == "model_switch" else "original"
            item = {
                "id": "one",
                "kind": kind,
                "comparison": {"after": {"model": suggested}},
            }
            calls = []

            def provider(**kwargs):
                calls.append(kwargs)
                return dict(
                    request_id="id",
                    model=actual,
                    answer="text",
                    input_tokens=2,
                    output_tokens=1,
                )

            with (
                patch.object(
                    sdk, "analyse_prompt", return_value=({"findings": [item]}, "short")
                ),
                patch.object(sdk, "request", side_effect=TimeoutError),
            ):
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
                self.assertEqual(calls, [{"model": actual, "prompt": text}])
                self.assertEqual(result["answer"], "text")
                self.assertEqual(
                    result["retry_receipt"]["finding_id"], "one" if accepted else None
                )

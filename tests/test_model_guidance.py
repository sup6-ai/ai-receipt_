import sys
import unittest
from pathlib import Path
from unittest.mock import patch
root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "integration"), str(root / "backend")]
from features import request_model_guidance
from model_selection import model_guidance
import hook as native_advice


class GuidanceTests(unittest.TestCase):
    def test_binary_advice(self):
        for score, expected in ((0.357, "lighter"), (0.5, "stronger"), (0.516, "stronger")):
            item = model_guidance(score)
            self.assertIn(expected, item["reason"])
            self.assertEqual(item["mode"], "advisory")
            self.assertNotIn("comparison", item)

    def test_privacy(self):
        for flag in ("sensitive", "context_heavy", "attachment_hint", "cache_hit", None):
            meta = {flag: True}
            request_model_guidance(meta, "test", {"routing_consent": bool(flag)})
            self.assertNotIn("routing_text", meta)

    def test_native_apps_send_prompt_without_opening_unpriced_popup(self):
        for platform in ("codex", "copilot"):
            cfg = dict(portable_advice=[platform], routing_consent=True)
            item = dict(model_guidance(.357), id="demo")
            with patch.object(native_advice, "request", return_value={"findings":[item]}) as api, patch.object(
                native_advice, "popup", return_value=dict(kind="model_guidance",status="accepted_manual")
            ) as popup, patch.object(native_advice, "caveman_proposal", return_value=("hello", [])):
                self.assertEqual(native_advice.run(platform, {"prompt":"hello"}, cfg), {})
                meta = api.call_args_list[0].args[1]
                self.assertEqual(meta["platform"], platform)
                self.assertEqual(meta["routing_text"], "hello")
                self.assertTrue(meta["model_guidance"])
                self.assertFalse(meta.get("routing_context_complete"))
                popup.assert_not_called()

    def test_comparison_prices_and_missing_catalogue(self):
        from model_selection import guidance_comparison
        def price(platform, model, now, tokens):
            return {"input": 2 if model == "gpt-6-luna" else 8}
        def compare(ids):
            item = guidance_comparison(.4, "codex", None, "gpt-6.3-astra", ids, 5, 0, price)
            return item["comparison"]
        self.assertIsNone(compare([])["potential_cost_percent"])
        result = compare(["gpt-6-luna"])
        self.assertTrue(result["configured_default"])
        self.assertEqual(result["potential_cost_percent"], 75)
        self.assertEqual(result["after"]["model"], "gpt-6-luna")

    def test_missing_price_and_strong_recommendation(self):
        from model_selection import guidance_comparison
        item = guidance_comparison(.6, "codex", "gpt-6-luna", None, ["gpt-6.3-astra"],
                                   8, 0, lambda *args: None)
        self.assertEqual(item["comparison"]["after"]["model"], "gpt-6.3-astra")
        self.assertIsNone(item["comparison"]["potential_usd_saved"])

    def test_original_switch_contract_and_decision(self):
        from model_selection import guidance_comparison
        item = guidance_comparison(.4, "codex", "gpt-6.3-astra", None, ["gpt-6-luna"],
                                   5, 0, lambda _, model, *args: {"input": 2 if model == "gpt-6-luna" else 8})
        item["id"] = "original-id"
        cfg = dict(portable_advice=["codex"], routing_consent=True)
        with patch.object(native_advice, "request", return_value={"findings":[item]}) as api, patch.object(
            native_advice, "popup", return_value=dict(kind="model_switch",status="accepted_manual")
        ) as popup, patch.object(native_advice, "caveman_proposal", return_value=("hello", [])):
            native_advice.run("codex", {"prompt":"hello","model":"gpt-6.3-astra"}, cfg)
            offered = popup.call_args.args[0][0]
            self.assertEqual(offered["kind"], "model_switch")
            self.assertEqual(offered["comparison"]["potential_cost_percent"], 75)
            self.assertEqual(api.call_args.args[:2], ("/api/decision", {"ids":["original-id"],"decision":"accepted_manual"}))
        item["comparison"]["potential_cost_percent"] = None
        advisory = native_advice.review_finding(item)
        self.assertIsNone(advisory)
        self.assertIn("comparison", item)

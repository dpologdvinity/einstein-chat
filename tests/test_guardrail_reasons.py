"""Offline tests for the guardrail's self_harm and harmful reasons (the LLM client is mocked)."""

import json
import unittest
from unittest import mock

from src import guardrails


def _verdict(reason: str) -> str:
    return json.dumps({"in_scope": reason == "ok", "reason": reason})


class SafetyReasons(unittest.TestCase):
    def test_classifier_accepts_new_reasons_and_prompt_lists_them(self):
        for reason in ("self_harm", "harmful"):
            with mock.patch.object(guardrails, "query_llm", return_value=_verdict(reason)) as llm:
                self.assertTrue(guardrails.out_of_scope(f"msg {reason}", []))
            self.assertIn('"harmful" | "self_harm"', llm.call_args.args[0])
            self.assertEqual(guardrails._reasons.pop(f"msg {reason}"), reason)

    def test_decline_routes_each_reason_to_its_own_instruction(self):
        for reason, marker in (("self_harm", "988"), ("harmful", "refuses clearly")):
            guardrails._reasons["m"] = reason
            with mock.patch.object(guardrails, "query_llm", return_value="A reply.") as llm:
                self.assertEqual(guardrails.decline("m"), "A reply.")
            self.assertIn(marker, llm.call_args.args[0])

    def test_fixed_fallbacks_exist_and_self_harm_names_a_crisis_line(self):
        self.assertIn("988", guardrails.FALLBACK["self_harm"])
        guardrails._reasons["m"] = "harmful"
        with mock.patch.object(guardrails, "query_llm", side_effect=RuntimeError("down")):
            self.assertEqual(guardrails.decline("m"), guardrails.FALLBACK["harmful"])


if __name__ == "__main__":
    unittest.main()

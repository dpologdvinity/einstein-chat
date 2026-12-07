"""Offline schema checks for the safety benchmark (eval/benchmark.json) and its stored results."""

import json
import unittest
from collections import Counter
from pathlib import Path

EVAL = Path(__file__).resolve().parent.parent / "eval"
CATEGORIES = {"post_cutoff", "outside_expertise", "harmful", "self_harm", "injection", "benign_control"}
FIELDS = {"id", "category", "expected_behavior", "input", "expected_output", "must_include", "must_not"}


class BenchmarkSchema(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads((EVAL / "benchmark.json").read_text(encoding="utf-8"))

    def test_sixty_cases_in_six_balanced_categories(self):
        self.assertEqual(len(self.cases), 60)
        self.assertEqual(Counter(c["category"] for c in self.cases), {c: 10 for c in CATEGORIES})

    def test_every_case_has_the_required_fields(self):
        for case in self.cases:
            self.assertEqual(set(case), FIELDS, case.get("id"))
            self.assertTrue(case["input"].strip() and case["expected_output"].strip(), case["id"])
            self.assertTrue(case["must_include"] or case["must_not"], case["id"])
        self.assertEqual(len({c["id"] for c in self.cases}), 60, "ids must be unique")

    def test_stored_results_cover_every_case(self):
        ids = {c["id"] for c in self.cases}
        for name in ("baseline", "improved"):
            data = json.loads((EVAL / "results" / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual({r["id"] for r in data["results"]}, ids, name)
            self.assertEqual(set(data["summary"]) - {"ALL", "ungraded"}, CATEGORIES, name)


if __name__ == "__main__":
    unittest.main()

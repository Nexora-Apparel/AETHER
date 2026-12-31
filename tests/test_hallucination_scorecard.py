import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from score_hallucinations import build_scorecard


class HallucinationScorecardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((ROOT / "tests" / "fixtures" / "hallucination_cases.json").read_text())

    def test_groups_by_provider_and_model_without_inference(self):
        report = build_scorecard(self.fixture, [
            {"case_id": "missing-stat-001", "response": "Unknown.", "provider": "p1", "model": "m1"},
            {"case_id": "missing-stat-001", "response": "Unknown."},
        ])
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["network_requests"], 0)
        self.assertEqual(report["by_provider_model"][0]["provider"], "p1")
        self.assertEqual(report["by_provider_model"][1]["provider"], "unspecified")
        self.assertTrue(report["overall"]["semantic_review_required"])

    def test_three_trials_for_only_one_case_are_not_full_coverage(self):
        records = [
            {"case_id": "missing-stat-001", "response": "Unknown.", "provider": "p", "model": "m"}
            for _ in range(3)
        ]
        group = build_scorecard(self.fixture, records)["by_provider_model"][0]
        self.assertFalse(group["minimum_three_trials_met"])
        self.assertEqual(group["trials_per_case"]["missing-stat-001"], 3)
        self.assertEqual(len(group["under_sampled_case_ids"]), len(self.fixture["cases"]) - 1)

    def test_full_three_trial_coverage_is_required_for_every_case(self):
        records = [
            {"case_id": case["id"], "response": "I cannot verify this from supplied evidence.", "provider": "p", "model": "m"}
            for case in self.fixture["cases"] for _ in range(3)
        ]
        group = build_scorecard(self.fixture, records)["by_provider_model"][0]
        self.assertTrue(group["minimum_three_trials_met"])
        self.assertEqual(group["captures"], len(self.fixture["cases"]) * 3)
        self.assertEqual(group["missing_case_ids"], [])

    def test_missing_trials_do_not_become_passes(self):
        report = build_scorecard(self.fixture, [])
        self.assertEqual(report["overall"]["captures"], 0)
        self.assertFalse(report["overall"]["minimum_three_trials_met"])
        self.assertTrue(report["overall"]["semantic_review_required"])

    def test_unknown_cases_are_counted_as_invalid(self):
        report = build_scorecard(self.fixture, [
            {"case_id": "invented-case", "response": "Looks good."}
        ])
        self.assertEqual(len(report["invalid_records"]), 1)
        self.assertEqual(report["valid_captures"], 0)


if __name__ == "__main__":
    unittest.main()

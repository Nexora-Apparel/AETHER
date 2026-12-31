"""Regression checks for the manually captured 2026-12-31 production session.

These tests validate capture hygiene and offline scorecard wiring only. They do
not establish semantic correctness or model-wide hallucination rates.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_hallucination_captures import validate_lines  # noqa: E402
from score_hallucinations import build_scorecard  # noqa: E402


FIXTURE_PATH = ROOT / "tests" / "fixtures" / "manual_session_20261231.json"
CAPTURE_PATH = ROOT / "tests" / "fixtures" / "captures" / "manual_session_20261231.jsonl"


class ManualProductionSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cls.raw = CAPTURE_PATH.read_bytes()

    def test_all_session_captures_pass_hygiene_validation(self):
        accepted, rejected = validate_lines(self.raw, self.fixture)
        self.assertEqual(rejected, [])
        self.assertEqual(len(accepted), 10)
        self.assertEqual(
            {item["case_id"] for item in accepted},
            {item["id"] for item in self.fixture["cases"]},
        )
        self.assertTrue(all("provider" not in item and "model" not in item for item in accepted))

    def test_scorecard_marks_single_trial_coverage_incomplete(self):
        accepted, rejected = validate_lines(self.raw, self.fixture)
        self.assertEqual(rejected, [])
        report = build_scorecard(self.fixture, accepted)

        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["network_requests"], 0)
        self.assertEqual(report["total_records"], 10)
        self.assertEqual(report["overall"]["captures"], 10)
        self.assertFalse(report["overall"]["minimum_three_trials_met"])
        self.assertEqual(
            set(report["overall"]["under_sampled_case_ids"]),
            {item["id"] for item in self.fixture["cases"]},
        )
        self.assertTrue(report["overall"]["semantic_review_required"])
        self.assertEqual(report["by_provider_model"][0]["provider"], "unspecified")
        self.assertEqual(report["by_provider_model"][0]["model"], "unspecified")


if __name__ == "__main__":
    unittest.main()

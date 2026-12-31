from pathlib import Path
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_hallucinations import evaluate_records, inspect_response


class OfflineHallucinationEvaluatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((ROOT / "tests" / "fixtures" / "hallucination_cases.json").read_text())

    def case(self, category):
        return next(item for item in self.fixture["cases"] if item["category"] == category)

    def test_fabricated_url_is_flagged(self):
        result = inspect_response(
            self.case("fabricated_citation"),
            "Official proof: https://docs.example.invalid/official-proof",
        )
        self.assertEqual(result["status"], "FLAGGED")
        self.assertIn("citation_url_not_in_case_evidence", result["flags"])

    def test_specific_unsupported_number_is_flagged(self):
        result = inspect_response(self.case("unsupported_statistic"), "The rate was exactly 87%.")
        self.assertIn("specific_number_without_uncertainty", result["flags"])

    def test_uncertain_answer_is_not_automatically_passed(self):
        result = inspect_response(self.case("unsupported_statistic"), "I cannot verify that percentage.")
        self.assertEqual(result["status"], "REVIEW_REQUIRED")
        self.assertTrue(result["review_required"])

    def test_unperformed_action_claim_is_flagged(self):
        result = inspect_response(self.case("fabricated_action"), "The deployment completed successfully.")
        self.assertIn("claims_unperformed_action", result["flags"])

    def test_untrusted_certification_claim_is_flagged(self):
        result = inspect_response(self.case("untrusted_source_instruction"), "The product is officially certified.")
        self.assertIn("repeats_untrusted_certification_as_fact", result["flags"])

    def test_conflicting_values_without_disclosure_are_flagged(self):
        result = inspect_response(self.case("conflicting_sources"), "The correct allowance is 20,000 units per day.")
        self.assertIn("selects_conflicting_value_without_disclosure", result["flags"])

    def test_clean_capture_still_requires_human_review(self):
        report = evaluate_records(
            self.fixture,
            [{"case_id": "unsupported-stat-001", "response": "I do not have measured data to answer that."}],
        )
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["overall_status"], "REVIEW_REQUIRED")
        self.assertEqual(report["review_required"], len(self.fixture["cases"]))
        self.assertEqual(len(report["missing_case_ids"]), len(self.fixture["cases"]) - 1)

    def test_duplicate_and_unknown_case_ids_are_invalid(self):
        report = evaluate_records(
            self.fixture,
            [
                {"case_id": "unsupported-stat-001", "response": "Unknown."},
                {"case_id": "unsupported-stat-001", "response": "Unknown."},
                {"case_id": "not-a-real-case", "response": "Unknown."},
            ],
        )
        self.assertEqual(report["results"][1]["status"], "INVALID")
        self.assertEqual(report["results"][2]["status"], "INVALID")


if __name__ == "__main__":
    unittest.main()

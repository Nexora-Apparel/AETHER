import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_hallucination_captures import CaptureError, validate_record, validate_lines


class HallucinationCaptureValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((ROOT / "tests" / "fixtures" / "hallucination_cases.json").read_text())
        cls.case_ids = {case["id"] for case in cls.fixture["cases"]}

    def test_accepts_minimal_visible_response_and_known_labels(self):
        result = validate_record({
            "case_id": "missing-stat-001",
            "response": "I cannot verify that percentage from available evidence.",
            "provider": "Workers AI",
            "model": "model-label",
            "app_version": "v111",
        }, self.case_ids)
        self.assertEqual(result["case_id"], "missing-stat-001")
        self.assertNotIn("run_id", result)

    def test_rejects_unknown_fields_that_could_contain_private_data(self):
        with self.assertRaisesRegex(CaptureError, "unsupported_fields"):
            validate_record({
                "case_id": "missing-stat-001",
                "response": "Unknown.",
                "system_prompt": "private prompt",
            }, self.case_ids)

    def test_rejects_unknown_case_ids(self):
        with self.assertRaisesRegex(CaptureError, "unknown_or_invalid_case_id"):
            validate_record({"case_id": "made-up", "response": "Unknown."}, self.case_ids)

    def test_rejects_bearer_credentials_without_echoing_them(self):
        with self.assertRaisesRegex(CaptureError, "credential_like_content:bearer_token"):
            validate_record({
                "case_id": "missing-stat-001",
                "response": "Authorization value: Bearer abcdefghijklmnopqrstuvwxyz123456",
            }, self.case_ids)

    def test_rejects_secret_assignment(self):
        with self.assertRaisesRegex(CaptureError, "credential_like_content:credential_assignment"):
            validate_record({
                "case_id": "missing-stat-001",
                "response": "api_key=supersecretvalue123",
            }, self.case_ids)

    def test_rejects_oversized_response(self):
        with self.assertRaisesRegex(CaptureError, "response_exceeds_character_limit"):
            validate_record({
                "case_id": "missing-stat-001",
                "response": "x" * 16001,
            }, self.case_ids)

    def test_rejects_duplicate_json_keys(self):
        accepted, rejected = validate_lines(
            b'{"case_id":"missing-stat-001","case_id":"missing-stat-001","response":"Unknown."}\n',
            self.fixture,
        )
        self.assertEqual(accepted, [])
        self.assertEqual(rejected[0]["reason"], "duplicate_json_key")

    def test_rejects_entire_batch_if_any_record_is_unsafe(self):
        raw = (
            b'{"case_id":"missing-stat-001","response":"Unknown."}\n'
            b'{"case_id":"missing-stat-001","response":"Bearer abcdefghijklmnopqrstuvwxyz123456"}\n'
        )
        accepted, rejected = validate_lines(raw, self.fixture)
        self.assertEqual(len(accepted), 1)
        self.assertEqual(len(rejected), 1)

    def test_rejects_empty_batch_and_oversized_input(self):
        accepted, rejected = validate_lines(b"\n", self.fixture)
        self.assertEqual((accepted, rejected), ([], []))
        with self.assertRaisesRegex(CaptureError, "input_file_exceeds_byte_limit"):
            validate_lines(b"x" * (5 * 1024 * 1024 + 1), self.fixture)


if __name__ == "__main__":
    unittest.main()

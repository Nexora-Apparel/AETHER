from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class HallucinationEvaluatorCliTests(unittest.TestCase):
    def test_cli_emits_report_and_returns_review_required(self):
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "responses.jsonl"
            output_path = Path(directory) / "report.json"
            input_path.write_text(
                json.dumps({
                    "case_id": "missing-stat-001",
                    "response": "I cannot verify an exact percentage from the available evidence.",
                }) + "\n",
                encoding="utf-8",
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "evaluate_hallucinations.py"),
                    str(input_path),
                    "--output",
                    str(output_path),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 2, completed.stderr)
            report = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(report["model_calls"], 0)
            self.assertEqual(report["overall_status"], "REVIEW_REQUIRED")
            self.assertEqual(report["cases_submitted"], 1)
            self.assertEqual(report["review_required"], 10)


if __name__ == "__main__":
    unittest.main()

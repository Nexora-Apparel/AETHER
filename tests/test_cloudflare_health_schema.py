from __future__ import annotations

import ast
import unittest
from pathlib import Path


class CloudflareHealthSchemaTests(unittest.TestCase):
    def test_health_endpoint_requires_and_reports_latest_diagnostic_migration(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "cloudflare" / "src" / "main.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(source)
        health = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "health"
        )
        constants = {
            node.value for node in ast.walk(health)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        self.assertIn("0014_diagnostic_evidence", constants)
        self.assertTrue(any(
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "diagnostic_migration"
            for node in ast.walk(health)
        ))


if __name__ == "__main__":
    unittest.main()

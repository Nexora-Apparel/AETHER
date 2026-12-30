from __future__ import annotations

import ast
import unittest
from pathlib import Path


class CloudflareHealthSchemaTests(unittest.TestCase):
    def test_health_endpoint_requires_and_reports_latest_mobile_migration(self):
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
        self.assertIn("0015_mobile_app_creator_media", constants)
        self.assertTrue(any(
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "mobile_migration"
            for node in ast.walk(health)
        ))


if __name__ == "__main__":
    unittest.main()


class ManualImprovementRouteTests(unittest.TestCase):
    def test_manual_trigger_is_owner_authenticated_and_uses_shared_runner(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "cloudflare" / "src" / "main.py"
        ).read_text(encoding="utf-8")
        tree = ast.parse(source)
        route = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "trigger_self_improvement"
        )
        calls = {
            node.func.id for node in ast.walk(route)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("_verified_owner", calls)
        self.assertIn("execute_improvement_cycle", calls)
        route_text = ast.get_source_segment(source, route) or ""
        self.assertIn('trigger="manual"', route_text)
        self.assertIn('"/v1/self-improvement/run"', source)

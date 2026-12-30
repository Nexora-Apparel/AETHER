from __future__ import annotations

import ast
import unittest
from pathlib import Path


class VeltrixCloudStorageRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (Path(__file__).resolve().parents[1] / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        cls.tree = ast.parse(cls.source)

    def test_all_mutating_storage_routes_require_verified_owner(self):
        names = {
            "create_cloud_file_upload", "get_cloud_file_upload", "upload_cloud_file_part",
            "complete_cloud_file_upload", "abort_cloud_file_upload",
            "delete_cloud_file",
        }
        routes = {
            node.name: node for node in self.tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name in names
        }
        self.assertEqual(set(routes), names)
        for name, route in routes.items():
            calls = {
                node.func.id for node in ast.walk(route)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            with self.subTest(route=name):
                self.assertIn("_verified_owner", calls)

    def test_media_content_is_streamed_from_private_r2_with_range_support(self):
        worker = next(
            node for node in self.tree.body
            if isinstance(node, ast.ClassDef) and node.name == "Default"
        )
        stream = next(
            node for node in worker.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "_stream_cloud_file"
        )
        text = ast.get_source_segment(self.source, stream) or ""
        self.assertIn("_verified_owner", text)
        self.assertIn("bucket.get", text)
        self.assertIn('"range": range_headers', text)
        self.assertIn("WorkerResponse", text)
        self.assertIn('"Cache-Control": "private, no-store"', text)


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app


class ControlPanelTests(unittest.TestCase):
    def test_control_panel_and_assets_are_served_same_origin_with_security_headers(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(
                database_path=Path(directory) / "panel.sqlite3",
                bootstrap_token="b" * 48,
            )
            with TestClient(app) as client:
                page = client.get("/")
                self.assertEqual(page.status_code, 200)
                self.assertIn("AETHER", page.text)
                self.assertIn('/static/app.js', page.text)
                self.assertIn("default-src 'self'", page.headers["content-security-policy"])
                self.assertEqual(page.headers["x-frame-options"], "DENY")
                script = client.get("/static/app.js")
                style = client.get("/static/style.css")
                manifest = client.get("/static/manifest.webmanifest")
                worker = client.get("/sw.js")
                self.assertEqual(script.status_code, 200)
                self.assertIn("sessionStorage", script.text)
                self.assertIn("refreshAccessToken", script.text)
                self.assertIn("refreshInFlight", script.text)
                self.assertIn('fetch("/v1/auth/refresh"', script.text)
                self.assertIn("response.status === 401", script.text)
                self.assertIn("recovery_codes", script.text)
                self.assertIn("recoveryDialog.showModal()", script.text)
                self.assertIn('register("/sw.js")', script.text)
                self.assertEqual(style.status_code, 200)
                self.assertIn("max-width:720px", style.text)
                self.assertEqual(json.loads(manifest.text)["display"], "standalone")
                self.assertEqual(worker.status_code, 200)
                self.assertEqual(worker.headers["service-worker-allowed"], "/")
                self.assertIn('url.pathname.startsWith("/v1/")', worker.text)

    def test_control_panel_does_not_expose_api_documentation(self):
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(database_path=Path(directory) / "panel.sqlite3")
            with TestClient(app) as client:
                self.assertEqual(client.get("/docs").status_code, 404)
                self.assertEqual(client.get("/openapi.json").status_code, 404)


if __name__ == "__main__":
    unittest.main()

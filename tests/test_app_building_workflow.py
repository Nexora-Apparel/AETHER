from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AppBuildingWorkflowContractTests(unittest.TestCase):
    def test_native_chat_is_prompted_for_full_stack_architecture_and_code(self):
        main = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn("senior full-stack architect", main)
        self.assertIn("complete code for requested modules", main)
        self.assertIn("focused tests and verification steps", main)
        self.assertIn("never push directly to main", main)

    def test_app_building_intents_route_to_coding_model(self):
        main = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn("build|app|scaffold|architecture|frontend|backend", main)

    def test_project_workspace_can_start_an_app_build_in_chat(self):
        app = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn('build.textContent = "Build with AETHER"', app)
        self.assertIn('Design and build this app project:', app)
        self.assertIn('$("#section-dialog").close()', app)

    def test_service_worker_cache_is_v13_and_mirrored(self):
        cloudflare = (ROOT / "cloudflare/public/sw.js").read_text()
        backend = (ROOT / "backend/app/api/static/sw.js").read_text()
        self.assertIn('const CACHE_NAME = "aether-shell-v15"', cloudflare)
        self.assertEqual(cloudflare, backend)


if __name__ == "__main__":
    unittest.main()

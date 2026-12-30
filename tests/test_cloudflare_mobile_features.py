from __future__ import annotations

import ast
import json
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class MobileExperienceMigrationTests(unittest.TestCase):
    def test_migration_creates_device_sessions_wishlist_and_media_budget(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE access_identities (owner_id TEXT PRIMARY KEY, email TEXT NOT NULL)"
        )
        migration = ROOT / "cloudflare" / "migrations" / "0015_mobile_app_creator_media.sql"
        connection.executescript(migration.read_text(encoding="utf-8"))
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertTrue({
            "creator_device_tokens", "creator_wishlist",
            "media_generation_daily_budget",
        }.issubset(tables))
        token_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(creator_device_tokens)")
        }
        self.assertTrue({"token_digest", "expires_at", "revoked_at", "last_used_at"}.issubset(token_columns))
        connection.close()


class MobileExperienceContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.main = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        cls.client = (ROOT / "cloudflare" / "public" / "static" / "app.js").read_text(encoding="utf-8")
        cls.html = (ROOT / "cloudflare" / "public" / "index.html").read_text(encoding="utf-8")
        cls.css = (ROOT / "cloudflare" / "public" / "static" / "style.css").read_text(encoding="utf-8")
        cls.sw = (ROOT / "cloudflare" / "public" / "sw.js").read_text(encoding="utf-8")

    def test_creator_device_tokens_are_signed_expiring_revocable_and_server_verified(self):
        for required in ("hmac.new", "hmac.compare_digest", "token_digest",
                         "expires_at", "revoked_at", "X-Aether-Device-Token",
                         "localStorage", "indexedDB"):
            self.assertIn(required, self.main + self.client)
        self.assertIn("CREATOR_SECRET", self.main)
        self.assertIn("AETHER_ENCRYPTION_KEY", self.main)

    def test_image_generation_uses_flux_then_keyless_pollinations_fallback(self):
        self.assertIn("@cf/black-forest-labs/flux-1-schnell", self.main)
        self.assertIn('"steps": 4', self.main)
        self.assertIn("image.pollinations.ai/prompt/", self.main)
        self.assertIn("media_generation_daily_budget", self.main)
        self.assertIn("pollinations-keyless-fallback", self.main)

    def test_video_generation_is_best_effort_and_has_storyboard_fallback(self):
        self.assertIn("text-to-video-ms-1.7b", self.main)
        self.assertIn('"storyboard_available": True', self.main)
        self.assertIn("generateStoryboard", self.client)
        self.assertIn("renderStoryboardCard", self.client)
        self.assertIn("video.controls = true", self.client)

    def test_live_progress_is_collapsible_and_does_not_render_plain_thinking_text(self):
        self.assertIn("createThinkingAccordion", self.client)
        self.assertIn("Thinking for ", self.client)
        self.assertIn("thinking-steps", self.client)
        self.assertIn("aria-expanded", self.client)
        self.assertIn("Thought for ", self.client)
        self.assertNotIn('addMessage("assistant", "Thinking…"', self.client)
        self.assertIn(".thinking-toggle", self.css)

    def test_pwa_is_standalone_and_service_worker_caches_shell_not_api(self):
        manifest = json.loads(
            (ROOT / "cloudflare" / "public" / "static" / "manifest.webmanifest").read_text()
        )
        self.assertEqual(manifest["display"], "standalone")
        self.assertIn("/static/icon.svg", [item["src"] for item in manifest["icons"]])
        self.assertIn('navigator.serviceWorker.register("/sw.js"', self.client)
        self.assertIn('if (url.pathname.startsWith("/v1/")) return;', self.sw)
        self.assertIn("aether-shell-v5", self.sw)
        self.assertIn("/static/icon-192.png", self.sw)
        self.assertIn("/static/icon-512.png", self.sw)
        icon_sources = [item["src"] for item in manifest["icons"]]
        self.assertIn("/static/icon-192.png", icon_sources)
        self.assertIn("/static/icon-512.png", icon_sources)
        self.assertIn('id="install-app-button"', self.html)
        self.assertIn("beforeinstallprompt", self.client)
        self.assertIn("appinstalled", self.client)
        self.assertIn('value="kilo"', self.html)
        self.assertIn('choice === "kilo"', self.client)
        self.assertIn("some free models may require data collection", self.client)
        self.assertIn("Kilo anonymous free-model routing enabled", self.client)
        self.assertIn("data-section=\"self-improvement\"", self.html)
        self.assertIn('data-prompt="Create a video of "', self.html)

    def test_self_improvement_section_exposes_owner_scoped_health_and_run_history(self):
        self.assertIn('@app.get("/v1/self-improvement/status")', self.main)
        self.assertIn('await _verified_owner(cf_access_jwt_assertion)', self.main)
        self.assertIn('await repository.recent_runs(8)', self.main)
        self.assertIn('await repository.scheduler_status()', self.main)
        self.assertIn('await repository.recent_diagnostic_findings(6)', self.main)
        self.assertIn('api("/v1/self-improvement/status")', self.client)
        self.assertIn('Recent cycles', self.client)
        self.assertIn('Diagnostic evidence', self.client)
        self.assertIn('Persisted lessons', self.client)
        self.assertIn('aether-shell-v6', self.sw)

    def test_chat_history_delete_is_directly_accessible_and_clears_device_cache(self):
        self.assertIn('@app.delete("/v1/conversations/{conversation_id}")', self.main)
        self.assertIn("delete_for_owner", self.main)
        self.assertIn("DELETE FROM conversation_messages", (ROOT / "cloudflare" / "src" / "chat_repository.py").read_text(encoding="utf-8"))
        self.assertIn('remove.hidden = false', self.client)
        self.assertNotIn("Hold for 5 seconds to reveal delete", self.client)
        self.assertIn('method: "DELETE"', self.client)
        self.assertIn('signal: null', self.client)
        self.assertIn('cacheDelete("conversation:" + conversationId)', self.client)
        self.assertIn('cacheWrite("conversation-list", conversations)', self.client)

    def test_owner_release_endpoint_checks_ci_and_agent_branch_before_merge(self):
        tree = ast.parse(self.main)
        route = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "approve_and_deploy_self_improvement"
        )
        source = ast.get_source_segment(self.main, route) or ""
        for marker in ("_verified_owner", "agent/self-improve-", "head_sha",
                       "check_runs", "completed", "success", "merge_method",
                       "pulls/{pr_number}/merge"):
            self.assertIn(marker, source)

    def test_wishlist_is_persisted_and_self_improvement_can_edit_only_exact_file(self):
        from cloudflare.src.self_improvement import validate_patch_path
        self.assertTrue(validate_patch_path("WISHLIST.md"))
        self.assertFalse(validate_patch_path("WISHLIST.md.evil"))
        self.assertIn("creator_wishlist", self.main)
        self.assertIn("aether_add_wishlist_item", self.client)
        self.assertIn("owner-visible engineering wishlist", (ROOT / "WISHLIST.md").read_text(encoding="utf-8"))

    def test_mobile_shell_retains_dark_design_and_existing_chat_composer(self):
        self.assertIn("--app-bg:#212121", self.css)
        self.assertIn("id=\"chat-form\"", self.html)
        self.assertIn("AETHER can make mistakes.", self.html)


if __name__ == "__main__":
    unittest.main()

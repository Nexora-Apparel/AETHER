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


    def test_basic_chat_survives_cloudflare_neuron_exhaustion_with_kilo_fallback(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        route = source[source.index("async def _complete_live_chat("):source.index("def _is_source_inspection_refusal")]
        self.assertIn('provider_mode in {"auto", "kilo"}', route)
        self.assertIn("KiloAnonymousFreeProvider(", route)
        self.assertIn("Cloudflare unavailable; trying Kilo Auto Free", route)
        # A casual prompt such as "You good?" must not require a search API or
        # an explicit search toggle before provider fallback can answer it.
        self.assertIn('provider_mode: Literal["auto"', source)
        self.assertIn('research_enabled: bool = True', source)

    def test_groq_is_first_auto_candidate_and_existing_fallbacks_remain_ordered(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        provider = (ROOT / "cloudflare" / "src" / "openrouter_runtime.py").read_text(encoding="utf-8")
        route = source[source.index("async def _complete_live_chat("):source.index("def _is_source_inspection_refusal")]
        groq = route.index('if provider_mode == "auto" and groq_key:')
        cloudflare = route.index('if provider_mode in {"auto", "cloudflare"} and ai_binding is not None:')
        kilo = route.index('if provider_mode in {"auto", "kilo"}:')
        openrouter = route.index('if provider_mode in {"auto", "kilo", "openrouter"}:')
        pollinations = route.index('OpenRouter unavailable; trying authenticated Pollinations.ai')
        self.assertEqual([groq, cloudflare, kilo, openrouter, pollinations],
                         sorted([groq, cloudflare, kilo, openrouter, pollinations]))
        self.assertIn('getattr(env, "GROQ_API_KEY", None)', source)
        self.assertIn('model = "openai/gpt-oss-120b"', provider)
        self.assertIn("Groq unavailable; continuing to existing provider fallbacks", route)


    def test_chat_streams_real_operational_events_and_has_no_fake_thinking_placeholders(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        client = (ROOT / "cloudflare" / "public" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('media_type="text/event-stream"', source)
        self.assertIn('await progress("action"', source)
        self.assertIn("async function chatStream", client)
        self.assertIn("appendThinkingEvent(pending, value)", client)
        self.assertNotIn("Preparing your request", client)
        self.assertNotIn("Requesting model output", client)
        self.assertIn("research_enabled: true", client)
        self.assertNotIn("search-toggle", client)
        self.assertNotIn("searchEnabled", client)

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
        self.assertIn("aether-shell-v20", self.sw)
        self.assertIn("Test Voice", self.client)
        self.assertIn("attempts >= 15", self.client)
        self.assertIn("utterance.pitch = 1.05", self.client)
        self.assertIn("max-height:75vh", self.css)
        self.assertIn("-webkit-overflow-scrolling:touch", self.css)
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
        self.assertIn('aether-shell-v20', self.sw)

    def test_private_storage_ui_supports_wifi_only_uploads_and_offline_media(self):
        self.assertIn('data-section="storage"', self.html)
        self.assertLess(self.html.index('data-section="tasks"'), self.html.index('data-section="storage"'))
        self.assertLess(self.html.index('data-section="storage"'), self.html.index('data-section="wishlist"'))
        self.assertIn('if (section === "storage")', self.client)
        self.assertIn('api("/v1/storage/files")', self.client)
        self.assertIn('method: "POST"', self.client)
        self.assertIn('X-File-Name', self.client)
        self.assertIn('aether-storage-wifi-only', self.client)
        self.assertIn('=== "true"', self.client)
        self.assertIn('Wi-Fi Only Mode (off by default)', self.client)
        self.assertIn('navigator.connection', self.client)
        self.assertIn('assertCreatorStorageWifi(wifiOnly, confirmWifi, "cloud download")', self.client)
        self.assertIn('Save offline', self.client)
        self.assertIn('Open offline', self.client)
        self.assertIn('offline-media:', self.client)
        self.assertIn('navigator.storage.estimate', self.client)
        self.assertIn('navigator.storage.persist', self.client)
        self.assertIn('20 MiB', self.client)
        self.assertIn('aether-shell-v20', self.sw)
        backend_sw = (ROOT / "backend" / "app" / "api" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn('aether-shell-v20', backend_sw)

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


class CreatorPrivateStorageTests(unittest.TestCase):
    def test_storage_migration_creates_owner_scoped_files_and_usage(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE access_identities (owner_id TEXT PRIMARY KEY, email TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO access_identities(owner_id,email) VALUES ('owner-a','a@example.test')")
        connection.execute("INSERT INTO access_identities(owner_id,email) VALUES ('owner-b','b@example.test')")
        migration = ROOT / "cloudflare" / "migrations" / "0016_private_creator_storage.sql"
        connection.executescript(migration.read_text(encoding="utf-8"))
        operation_budget_migration = ROOT / "cloudflare" / "migrations" / "0017_creator_storage_operation_budgets.sql"
        connection.executescript(operation_budget_migration.read_text(encoding="utf-8"))
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        self.assertTrue({"creator_storage_files", "creator_storage_usage"}.issubset(tables))
        usage_columns = {row[1] for row in connection.execute("PRAGMA table_info(creator_storage_usage)")}
        self.assertTrue({"budget_month", "class_a_operations", "class_b_operations"}.issubset(usage_columns))
        migration_versions = {row[0] for row in connection.execute("SELECT version FROM schema_migrations")}
        self.assertIn("0015_mobile_app_creator_media", migration_versions)
        self.assertIn("0017_creator_storage_operation_budgets", migration_versions)
        connection.execute(
            """INSERT INTO creator_storage_files
               (file_id,owner_id,object_key,file_name,content_type,size_bytes,created_at)
               VALUES ('file-1','owner-a','private/key','photo.jpg','image/jpeg',10,'2026-12-30')"""
        )
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO creator_storage_files
                   (file_id,owner_id,object_key,file_name,content_type,size_bytes,created_at)
                   VALUES ('file-2','owner-b','private/key','other.jpg','image/jpeg',10,'2026-12-30')"""
            )
        connection.close()

    def test_quota_reservation_is_atomic_and_rejects_over_limit(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE creator_storage_usage (owner_id TEXT PRIMARY KEY, used_bytes INTEGER NOT NULL, updated_at TEXT NOT NULL)"
        )
        quota = 100
        sql = """INSERT INTO creator_storage_usage(owner_id,used_bytes,updated_at)
                 VALUES (?,?,?)
                 ON CONFLICT(owner_id) DO UPDATE SET
                   used_bytes=creator_storage_usage.used_bytes+excluded.used_bytes,
                   updated_at=excluded.updated_at
                 WHERE creator_storage_usage.used_bytes+excluded.used_bytes<=?"""
        connection.execute(sql, ("owner-a", 70, "now", quota))
        self.assertEqual(connection.execute(
            "SELECT used_bytes FROM creator_storage_usage WHERE owner_id='owner-a'"
        ).fetchone()[0], 70)
        connection.execute(sql, ("owner-a", 40, "now", quota))
        self.assertEqual(connection.execute(
            "SELECT used_bytes FROM creator_storage_usage WHERE owner_id='owner-a'"
        ).fetchone()[0], 70)
        self.assertEqual(connection.execute(
            "SELECT changes()"
        ).fetchone()[0], 0)
        connection.close()

    def test_storage_routes_require_owner_scope_and_support_private_ranges(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        expected = {
            "upload_creator_file": "/v1/storage/files",
            "list_creator_files": "/v1/storage/files",
            "download_creator_file": "/v1/storage/files/{file_id}",
            "delete_creator_file": "/v1/storage/files/{file_id}",
            "creator_storage_usage": "/v1/storage/usage",
        }
        for name, route_path in expected.items():
            node = next(item for item in tree.body
                        if isinstance(item, ast.AsyncFunctionDef) and item.name == name)
            decorators = [ast.get_source_segment(source, item) or "" for item in node.decorator_list]
            self.assertTrue(any(route_path in item for item in decorators))
            self.assertIn("_verified_owner", ast.get_source_segment(source, node) or "")
        self.assertIn("file_id = ? AND owner_id = ?", source)
        self.assertIn('await bucket.put(object_key, raw)', source)
        self.assertIn('await bucket.get(row["object_key"]', source)
        self.assertIn('await _creator_storage_bucket().delete(row["object_key"])', source)
        self.assertIn('request.headers.get("range")', source)
        self.assertIn('"X-Content-Type-Options": "nosniff"', source)
        self.assertIn("_CREATOR_STORAGE_QUOTA_BYTES = 8 * 1024 * 1024 * 1024", source)
        self.assertIn("_CREATOR_STORAGE_FILE_LIMIT_BYTES = 20 * 1024 * 1024", source)
        self.assertIn("_CREATOR_CLASS_A_MONTHLY_CAP = 900_000", source)
        self.assertIn("_CREATOR_CLASS_B_MONTHLY_CAP = 9_000_000", source)
        self.assertIn("async def _reserve_creator_storage_read", source)
        self.assertIn("0017_creator_storage_operation_budgets", source)


if __name__ == "__main__":
    unittest.main()


class ProjectsGoalsRenderingTests(unittest.TestCase):
    def test_projects_goals_are_rendered_as_safe_structured_rows(self):
        source = (ROOT / "cloudflare" / "public" / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('section === "goals" ? "article" : "div"', source)
        self.assertIn('replace(/\\\\n/g, "\\n")', source)
        self.assertIn('content.replaceChildren(list)', source)
        self.assertIn('item.status || (section === "goals" ? "Not started"', source)


class AndroidScrollingRegressionTests(unittest.TestCase):
    def test_chat_scroll_region_supports_android_touch_and_constrained_flex(self):
        css = (ROOT / "cloudflare" / "public" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn("height:calc(100vh - 56px);height:calc(100dvh - 56px)", css)
        self.assertIn("flex:1 1 0%;width:100%;height:100%;min-width:0;min-height:0", css)
        self.assertIn("-webkit-overflow-scrolling:touch;overscroll-behavior-y:contain;touch-action:pan-y", css)

    def test_modal_uses_one_touch_scroll_container_without_nested_scroll_trap(self):
        css = (ROOT / "cloudflare" / "public" / "static" / "style.css").read_text(encoding="utf-8")
        self.assertIn(".memory-dialog-content{padding:20px;max-height:75dvh;max-height:75vh;overflow-x:hidden;overflow-y:auto", css)
        self.assertIn(".memory-content{max-height:none;overflow:visible;touch-action:auto", css)

    def test_service_worker_cache_version_is_synchronized(self):
        cloudflare = (ROOT / "cloudflare" / "public" / "sw.js").read_text(encoding="utf-8")
        packaged = (ROOT / "backend" / "app" / "api" / "static" / "sw.js").read_text(encoding="utf-8")
        self.assertIn('const CACHE_NAME = "aether-shell-v20"', cloudflare)
        self.assertEqual(cloudflare, packaged)


class CreatorStorageMultipartMigrationTests(unittest.TestCase):
    def test_migration_creates_owner_scoped_resumable_upload_tables(self):
        connection = sqlite3.connect(":memory:")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("CREATE TABLE access_identities (owner_id TEXT PRIMARY KEY, email TEXT NOT NULL)")
        connection.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        migrations = ROOT / "cloudflare" / "migrations"
        for name in (
            "0016_private_creator_storage.sql",
            "0017_creator_storage_operation_budgets.sql",
            "0018_creator_storage_multipart_uploads.sql",
        ):
            connection.executescript((migrations / name).read_text(encoding="utf-8"))
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertTrue({
            "creator_storage_uploads", "creator_storage_upload_parts",
            "creator_storage_files", "creator_storage_usage",
        }.issubset(tables))
        upload_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(creator_storage_uploads)")
        }
        self.assertTrue({
            "owner_id", "file_id", "object_key", "r2_upload_id",
            "total_size_bytes", "part_size_bytes", "expected_parts",
            "reserved_class_a", "expires_at",
        }.issubset(upload_columns))
        part_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(creator_storage_upload_parts)")
        }
        self.assertTrue({"upload_id", "part_number", "etag", "size_bytes"}.issubset(part_columns))
        versions = {
            row[0] for row in connection.execute("SELECT version FROM schema_migrations")
        }
        self.assertIn("0018_creator_storage_multipart_uploads", versions)
        connection.close()


class CreatorStorageMultipartContractTests(unittest.TestCase):
    def test_multipart_routes_are_owner_scoped_and_use_r2_native_api(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        for required in (
            '"/v1/storage/uploads"',
            '"/v1/storage/uploads/{upload_id}"',
            '"/v1/storage/uploads/{upload_id}/parts/{part_number}"',
            '"/v1/storage/uploads/{upload_id}/complete"',
            '"/v1/storage/uploads/{upload_id}"',
            "createMultipartUpload",
            "resumeMultipartUpload",
            "uploadPart",
            ".complete(uploaded_parts)",
            ".abort()",
            "owner.owner_id",
            "_CREATOR_STORAGE_MULTIPART_MAX_BYTES = 1024 * 1024 * 1024",
            "_CREATOR_STORAGE_PART_BYTES = 8 * 1024 * 1024",
        ):
            self.assertIn(required, source)

    def test_reservation_supports_multiple_class_a_operations(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        self.assertIn("operation_count: int = 1", source)
        self.assertIn("class_a_operations + excluded.class_a_operations", source)
        self.assertIn("<= ?", source)

    def test_multipart_completion_rejects_expired_sessions(self):
        source = (ROOT / "cloudflare" / "src" / "main.py").read_text(encoding="utf-8")
        start = source.index("async def complete_creator_storage_upload")
        end = source.index('@app.delete("/v1/storage/uploads/{upload_id}")', start)
        completion = source[start:end]
        self.assertIn('upload.get("expires_at")', completion)
        self.assertIn('detail="Upload session expired; start a new upload"', completion)
        self.assertLess(
            completion.index('detail="Upload session expired; start a new upload"'),
            completion.index("bucket.head(upload[\"object_key\"])"),
        )

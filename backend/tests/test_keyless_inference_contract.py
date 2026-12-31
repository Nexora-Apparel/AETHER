from pathlib import Path
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


class KeylessInferenceContractTests(unittest.TestCase):
    def test_cloudflare_native_ai_binding_is_configured(self):
        config = tomllib.loads((ROOT / "cloudflare/wrangler.toml").read_text())
        self.assertEqual(config["ai"]["binding"], "AI")

    def test_interactive_openrouter_and_cron_cloudflare_paths_are_separate(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        cron = (ROOT / "cloudflare/src/task_worker.py").read_text()
        self.assertIn('getattr(env, "AI", None)', source)
        self.assertIn("OPENROUTER_API_KEY", source)
        self.assertIn("0011_openrouter_live_quota", source)
        self.assertIn("@cf/qwen/qwen2.5-coder-32b-instruct", cron)
        self.assertIn("@cf/meta/llama-3.3-70b-instruct-fp8-fast", cron)
        self.assertNotIn("OPENROUTER_API_KEY", cron)
        self.assertNotIn("OpenRouterLiveProvider", cron)

    def test_default_cloudflare_environment_has_no_provider_api_key_requirements(self):
        example = (ROOT / ".env.example").read_text()
        self.assertIn("OPENROUTER_API_KEY=", example)
        self.assertIn("POLLINATIONS_API_KEY=", example)
        for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
            with self.subTest(key=key):
                self.assertNotIn(key, example)

    def test_three_provider_modes_are_available_and_auto_is_default(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("https://js.puter.com/v2/", html)
        self.assertIn('<option value="auto" selected>AETHER Auto · Smart Routing ▾</option>', html)
        self.assertIn('<option value="cloudflare">Cloudflare · Everyday &amp; Fast ▾</option>', html)
        self.assertIn('<option value="openrouter">OpenRouter · Heavy Coding ▾</option>', html)
        self.assertIn('let activeModelDriver = "auto";', script)
        self.assertIn('provider_mode: activeModelDriver', script)
        self.assertIn('aether-provider-mode', script)
        self.assertIn('let puterModel = "claude-opus-5-5";', script)
        self.assertIn("Puter uses your account allowance", script)
        self.assertIn('"/v1/assistant/turn"', script)
        self.assertNotIn("Powered by Puter", html)
        self.assertIn("AETHER can make mistakes.", html)

    def test_manual_modes_keep_provider_fallback_and_free_quota_policy(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('const fallback = await chatStream(', script)
        self.assertIn("Puter is unavailable or its allowance is exhausted. Switched to Cloudflare Workers AI.", script)
        self.assertIn('activeModelDriver = "cloudflare";', script)
        self.assertIn("@cf/qwen/qwen2.5-coder-32b-instruct", source)
        self.assertIn("@cf/meta/llama-3.3-70b-instruct-fp8-fast", source)
        self.assertIn("OpenRouterLiveProvider", source)
        self.assertIn("if pollinations_key:", source)

    def test_pollinations_authenticated_and_keyless_text_routes_are_separated(self):
        provider = (ROOT / "cloudflare/src/openrouter_runtime.py").read_text()
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('authenticated_endpoint = "https://gen.pollinations.ai/v1/chat/completions"', provider)
        self.assertIn('anonymous_endpoint = "https://text.pollinations.ai/openai"', provider)
        self.assertIn('headers["Authorization"] = f"Bearer {self._key}"', provider)
        self.assertIn('endpoint = self.authenticated_endpoint if self._key else self.anonymous_endpoint', provider)
        self.assertIn('PollinationsLiveProvider(pollinations_key).complete(', source)
        self.assertIn('OpenRouter unavailable; trying Pollinations keyless text fallback', source)

    def test_pollinations_image_secret_stays_server_side(self):
        provider = (ROOT / "cloudflare/src/openrouter_runtime.py").read_text()
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('class PollinationsImageProvider:', provider)
        self.assertIn('{"Authorization": f"Bearer {self._key}", "Accept": "image/*"}', provider)
        self.assertIn('PollinationsImageProvider(pollinations_key).generate(prompt)', source)
        self.assertIn('getattr(env, "POLLINATIONS_API_KEY", None)', source)

    def test_closed_fullscreen_dialogs_are_never_rendered_over_chat(self):
        css = (ROOT / "cloudflare/public/static/style.css").read_text()
        html = (ROOT / "cloudflare/public/index.html").read_text()
        self.assertIn('dialog:not([open]){display:none!important}', css)
        self.assertIn('.section-page[open],.memory-page[open]{display:flex}', css)
        self.assertNotIn('<dialog id="memory-dialog" class="memory-dialog memory-page" open', html)
        self.assertNotIn('<dialog id="section-dialog" class="memory-dialog section-page" open', html)
        self.assertNotIn('<dialog id="creator-dialog" class="memory-dialog" open', html)

    def test_pwa_restores_to_chat_and_refreshes_cached_shell(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        worker = (ROOT / "cloudflare/public/sw.js").read_text()
        self.assertIn('let activeView = "chat";', script)
        self.assertIn('setActiveView("chat");', script)
        self.assertIn('window.addEventListener("pageshow", resetInitialView);', script)
        self.assertIn('const CACHE_NAME = "aether-shell-v20";', worker)

    def test_pollinations_is_not_misrepresented_as_anonymous_fallback(self):
        docs = (ROOT / "docs/KEYLESS_INFERENCE_ARCHITECTURE.md").read_text()
        self.assertIn("requires a secret key for generation", docs)
        self.assertIn("not a keyless or guaranteed-free service", docs)


    def test_auto_failover_chains_kilo_openrouter_and_pollinations(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        provider = (ROOT / "cloudflare/src/openrouter_runtime.py").read_text()
        self.assertIn("Kilo Auto Free ", source)
        self.assertIn("falling back to OpenRouter :free", source)
        self.assertIn("OpenRouter unavailable; trying authenticated Pollinations.ai", source)
        self.assertIn("OpenRouter unavailable; trying Pollinations keyless text fallback", source)
        self.assertIn("last_failure_reason = \"rate_limited\"", provider)
        self.assertIn("PollinationsLiveProvider(pollinations_key)", source)
        self.assertIn("PollinationsImageProvider(pollinations_key)", source)
        self.assertIn('let activeView = "chat";', script)
        self.assertIn("resetInitialView();", script)
        self.assertIn("Authorization", provider)

    def test_cloudflare_daily_quota_is_persisted_and_skips_second_model(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        migration = (ROOT / "cloudflare/migrations/0020_workers_ai_quota_state.sql").read_text()
        self.assertIn("workers_ai_quota_state", source)
        self.assertIn("Cloudflare daily Neurons quota already exhausted; skipping both model retries", source)
        self.assertIn("daily quota exhausted; skipping its second model", source)
        self.assertIn("workers_ai_quota_state", migration)
        self.assertIn("0020_workers_ai_quota_state", migration)

    def test_repository_inspection_does_not_launch_redundant_research(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn("not repository_inspection_requested", source)
        self.assertIn('"TRUSTED SERVER-VERIFIED REPOSITORY EVIDENCE', source)
        self.assertIn('"exception_inventory": inspection.get("exception_inventory")', source)
        self.assertIn('"blob_sha"', source)
        self.assertNotIn('str(item.get("content", ""))[:5000]', source)
        self.assertNotIn('}, ensure_ascii=False)[:24000]', source)

    def test_android_scroll_is_not_globally_cancelled(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        css = (ROOT / "cloudflare/public/static/style.css").read_text()
        self.assertNotIn('document.addEventListener("touchmove"', script)
        self.assertIn("height:100dvh", css)
        self.assertIn("overscroll-behavior-y:contain", css)
        self.assertIn("padding-bottom:96px", css)
        self.assertIn("min-width:0;white-space:nowrap", css)


if __name__ == "__main__":
    unittest.main()
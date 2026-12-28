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
        self.assertIn('getattr(runtime_env, "AI", None)', source)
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
        self.assertIn('puterModel = choice === "sonnet" ? "claude-sonnet-5-5" : "claude-opus-5-5";', script)
        self.assertIn("Puter uses your account allowance", script)
        self.assertIn('"/v1/assistant/turn"', script)
        self.assertNotIn("Powered by Puter", html)
        self.assertIn("AETHER can make mistakes.", html)

    def test_manual_modes_keep_provider_fallback_and_free_quota_policy(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('const fallback = await api("/v1/chat"', script)
        self.assertIn("Puter is unavailable or its allowance is exhausted. Switched to Cloudflare Workers AI.", script)
        self.assertIn('activeModelDriver = "cloudflare";', script)
        self.assertIn("@cf/qwen/qwen2.5-coder-32b-instruct", source)
        self.assertIn("@cf/meta/llama-3.3-70b-instruct-fp8-fast", source)
        self.assertIn('getattr(runtime_env, "AI", None)', source)
        self.assertIn("OpenRouterLiveProvider", source)
        self.assertIn('if provider_mode != "cloudflare" and pollinations_key', source)

    def test_pollinations_is_not_misrepresented_as_anonymous_fallback(self):
        docs = (ROOT / "docs/KEYLESS_INFERENCE_ARCHITECTURE.md").read_text()
        self.assertIn("requires a secret key for generation", docs)
        self.assertIn("not a keyless or guaranteed-free service", docs)


if __name__ == "__main__":
    unittest.main()

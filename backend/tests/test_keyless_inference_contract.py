from pathlib import Path
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[2]


class KeylessInferenceContractTests(unittest.TestCase):
    def test_cloudflare_native_ai_binding_is_configured(self):
        config = tomllib.loads((ROOT / "cloudflare/wrangler.toml").read_text())
        self.assertEqual(config["ai"]["binding"], "AI")

    def test_cloudflare_chat_and_cron_use_native_binding(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('getattr(env, "AI", None)', source)
        self.assertIn('getattr(runtime_env, "AI", None)', source)
        self.assertIn("@cf/zai-org/glm-4.7-flash", source)

    def test_default_cloudflare_environment_has_no_provider_api_key_requirements(self):
        example = (ROOT / ".env.example").read_text()
        for key in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
            with self.subTest(key=key):
                self.assertNotIn(key, example)

    def test_claude_opus_is_the_interactive_default_and_sonnet_is_fast_tier(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("https://js.puter.com/v2/", html)
        self.assertIn('<option value="opus" selected>Claude Opus 5.5</option>', html)
        self.assertIn('<option value="sonnet">Claude Sonnet 5.5 · Fast</option>', html)
        self.assertIn('let activeModelDriver = "puter";', script)
        self.assertIn('let puterModel = "claude-opus-5-5";', script)
        self.assertIn('puterModel = choice === "sonnet" ? "claude-sonnet-5-5" : "claude-opus-5-5";', script)
        self.assertIn("Puter uses your account allowance", script)
        self.assertIn("saved in AETHER", script)
        self.assertIn("encrypted D1 chat history", script)
        self.assertIn('"/v1/assistant/turn"', script)
        self.assertNotIn("not saved in AETHER encrypted chat history", script)
        self.assertIn("Powered by Puter", html)

    def test_cloudflare_is_automatic_interactive_fallback_and_headless_cron_engine(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('const fallback = await api("/v1/chat"', script)
        self.assertIn("Claude is unavailable for this turn. Cloudflare Workers AI answered", script)
        self.assertIn('getattr(runtime_env, "AI", None)', source)
        self.assertIn("@cf/zai-org/glm-4.7-flash", source)

    def test_pollinations_is_not_misrepresented_as_anonymous_fallback(self):
        docs = (ROOT / "docs/KEYLESS_INFERENCE_ARCHITECTURE.md").read_text()
        self.assertIn("generation requests require a secret key", docs)
        self.assertIn("fictitious anonymous quota bucket", docs)


if __name__ == "__main__":
    unittest.main()

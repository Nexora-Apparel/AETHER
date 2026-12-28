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

    def test_puter_driver_is_opt_in_and_discloses_user_pays_and_non_persistence(self):
        html = (ROOT / "cloudflare/public/index.html").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("https://js.puter.com/v2/", html)
        self.assertIn("claude-sonnet-5-5", script)
        self.assertIn("claude-opus-5-5", script)
        self.assertIn("Puter.js sends this chat to Puter", script)
        self.assertIn("not saved in AETHER encrypted D1 history", script)
        self.assertIn("Powered by Puter", html)

    def test_pollinations_is_not_misrepresented_as_anonymous_fallback(self):
        docs = (ROOT / "docs/KEYLESS_INFERENCE_ARCHITECTURE.md").read_text()
        self.assertIn("generation requests require a secret key", docs)
        self.assertIn("fictitious anonymous quota bucket", docs)


if __name__ == "__main__":
    unittest.main()

from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[2]


def test_cloudflare_native_ai_binding_is_configured():
    config = tomllib.loads((ROOT / "cloudflare/wrangler.toml").read_text())
    assert config["ai"]["binding"] == "AI"


def test_cloudflare_chat_and_cron_use_native_binding():
    source = (ROOT / "cloudflare/src/main.py").read_text()
    assert 'getattr(env, "AI", None)' in source
    assert 'getattr(runtime_env, "AI", None)' in source
    assert "@cf/zai-org/glm-4.7-flash" in source


def test_default_cloudflare_environment_has_no_provider_api_key_requirements():
    example = (ROOT / ".env.example").read_text()
    for key in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "NVIDIA_API_KEY"):
        assert key not in example


def test_puter_driver_is_opt_in_and_discloses_user_pays_and_non_persistence():
    html = (ROOT / "cloudflare/public/index.html").read_text()
    script = (ROOT / "cloudflare/public/static/app.js").read_text()
    assert "https://js.puter.com/v2/" in html
    assert "claude-sonnet-5-5" in script
    assert "claude-opus-5-5" in script
    assert "Powered by Puter" in html
    assert "Puter.js sends this chat to Puter" in script
    assert "not saved in AETHER encrypted D1 history" in script


def test_pollinations_is_not_misrepresented_as_anonymous_fallback():
    docs = (ROOT / "docs/KEYLESS_INFERENCE_ARCHITECTURE.md").read_text()
    assert "generation requests require a secret key" in docs
    assert "fictitious anonymous quota bucket" in docs
import unittest

from cloudflare.src.provider_routing import (
    CLOUDFLARE_CHAT_MODEL,
    cloudflare_model_for_mode,
    cloudflare_models_for_mode,
    normalize_provider_mode,
    should_use_openrouter,
)


class ProviderRoutingTests(unittest.TestCase):
    def test_auto_routes_everyday_chat_to_cloudflare(self):
        for message in ("Hello", "What is the weather like?", "Explain photosynthesis simply"):
            with self.subTest(message=message):
                self.assertFalse(should_use_openrouter("auto", message))

    def test_auto_keeps_conceptual_technical_questions_on_cloudflare(self):
        self.assertFalse(should_use_openrouter("auto", "What is Python?"))
        self.assertFalse(should_use_openrouter("auto", "Explain what an API is"))

    def test_auto_routes_engineering_work_to_openrouter(self):
        for message in (
            "Debug this Python traceback",
            "Design the architecture for this API",
            "Implement a TypeScript function",
            "Review this repository and fix the bug",
        ):
            with self.subTest(message=message):
                self.assertTrue(should_use_openrouter("auto", message))

    def test_cloudflare_mode_never_uses_openrouter(self):
        self.assertFalse(should_use_openrouter("cloudflare", "Build a Python API"))

    def test_openrouter_mode_always_prefers_openrouter(self):
        self.assertTrue(should_use_openrouter("openrouter", "Hi there"))

    def test_kilo_mode_never_uses_openrouter_even_for_coding(self):
        self.assertFalse(should_use_openrouter("kilo", "Implement a Python API"))

    def test_nvidia_mode_never_uses_openrouter_even_for_coding(self):
        self.assertFalse(should_use_openrouter("nvidia", "Implement a Python API"))

    def test_cloudflare_mode_pins_requested_everyday_model(self):
        self.assertEqual(
            cloudflare_model_for_mode("cloudflare", "write code"),
            CLOUDFLARE_CHAT_MODEL,
        )

    def test_auto_uses_coder_model_for_coding_fallback(self):
        self.assertEqual(
            cloudflare_model_for_mode("auto", "debug this Python code"),
            "@cf/qwen/qwen2.5-coder-32b-instruct",
        )


    def test_cloudflare_inference_has_same_provider_fallback(self):
        self.assertEqual(
            cloudflare_models_for_mode("cloudflare", "hello"),
            (CLOUDFLARE_CHAT_MODEL, "@cf/qwen/qwen2.5-coder-32b-instruct"),
        )
        self.assertEqual(
            cloudflare_models_for_mode("auto", "debug this Python code"),
            ("@cf/qwen/qwen2.5-coder-32b-instruct", CLOUDFLARE_CHAT_MODEL),
        )

    def test_kilo_mode_is_preserved_and_unknown_mode_defaults_to_auto(self):
        self.assertEqual(normalize_provider_mode("kilo"), "kilo")
        self.assertEqual(normalize_provider_mode("nvidia"), "nvidia")
        self.assertEqual(normalize_provider_mode("unexpected"), "auto")


if __name__ == "__main__":
    unittest.main()

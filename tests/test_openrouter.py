import unittest

from backend.app.models.openrouter import (
    OPENROUTER_REQUESTED_FREE_MODELS,
    build_openrouter_free_router,
)


class OpenRouterFreeRouterTests(unittest.TestCase):
    def test_requested_free_model_ids_are_registered(self):
        router = build_openrouter_free_router("test-key")
        records = router._registry.eligible(router._policy)
        self.assertEqual(tuple(record.model_id for record in records), OPENROUTER_REQUESTED_FREE_MODELS)
        self.assertEqual(len(router._providers), 3)

    def test_paid_model_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "':free'"):
            build_openrouter_free_router("test-key", model_id="z-ai/glm-5.3")

    def test_empty_api_key_is_rejected(self):
        with self.assertRaises(ValueError):
            build_openrouter_free_router(" ")

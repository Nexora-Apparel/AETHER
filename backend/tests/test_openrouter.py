import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.app.api.openrouter_app import create_openrouter_app
from backend.app.models.openrouter import (
    OpenRouterFreeQuotaClient,
    OpenRouterQuotaError,
    OPENROUTER_REQUESTED_FREE_MODELS,
    build_openrouter_free_router,
)


class FakeQuotaTransport:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    async def get_json(self, url, headers, timeout_seconds):
        self.calls.append((url, headers, timeout_seconds))
        return self.payload


class OpenRouterQuotaTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_provider_reported_remaining_free_requests(self):
        transport = FakeQuotaTransport({
            "data": {"free_model_daily_requests": {"used": 12, "limit": 50, "remaining": 38}}
        })
        client = OpenRouterFreeQuotaClient(
            "test-key", transport=transport
        )
        remaining = await client.remaining_free_requests()
        self.assertEqual(remaining, 38)
        self.assertEqual(
            transport.calls[0][0],
            "https://openrouter.ai/api/v1/key",
        )
        self.assertEqual(
            transport.calls[0][1]["Authorization"],
            "Bearer test-key",
        )

    async def test_missing_or_invalid_quota_fails_closed(self):
        for payload in (
            {},
            {"data": {"free_model_daily_requests": {}}},
            {"data": {"free_model_daily_requests": {"remaining": -1}}},
            {"data": {"free_model_daily_requests": {"remaining": True}}},
        ):
            with self.subTest(payload=payload):
                client = OpenRouterFreeQuotaClient(
                    "test-key", transport=FakeQuotaTransport(payload)
                )
                with self.assertRaises(OpenRouterQuotaError):
                    await client.remaining_free_requests()

    async def test_transport_failure_is_sanitized(self):
        class BrokenTransport:
            async def get_json(self, *args, **kwargs):
                raise RuntimeError("Bearer super-secret")

        client = OpenRouterFreeQuotaClient(
            "super-secret", transport=BrokenTransport()
        )
        with self.assertRaises(OpenRouterQuotaError) as caught:
            await client.remaining_free_requests()
        self.assertNotIn("super-secret", str(caught.exception))

    async def test_environment_app_factory_requires_and_uses_secrets_without_network(self):
        key = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as directory:
            environment = {
                "OPENROUTER_API_KEY": "test-openrouter-key",
                "AETHER_CHECKPOINT_KEY": key,
                "AETHER_BOOTSTRAP_TOKEN": "b" * 48,
                "AETHER_DB_PATH": str(Path(directory) / "aether.sqlite3"),
            }
            with patch.dict(os.environ, environment, clear=False):
                app = create_openrouter_app()
            self.assertIsNotNone(app)
            self.assertTrue(any(route.path == "/v1/tasks" for route in app.routes))

    async def test_environment_app_factory_boots_without_provider_key(self):
        key = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")
        with tempfile.TemporaryDirectory() as directory:
            environment = {
                "OPENROUTER_API_KEY": "",
                "AETHER_CHECKPOINT_KEY": key,
                "AETHER_BOOTSTRAP_TOKEN": "b" * 48,
                "AETHER_DB_PATH": str(Path(directory) / "aether.sqlite3"),
            }
            with patch.dict(os.environ, environment, clear=False):
                app = create_openrouter_app()
            self.assertIsNotNone(app)
            self.assertIsNone(app.state.worker)
            self.assertTrue(any(route.path == "/v1/tasks" for route in app.routes))

    async def test_environment_app_factory_still_requires_bootstrap_secret(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "AETHER_CHECKPOINT_KEY": "", "AETHER_BOOTSTRAP_TOKEN": ""}, clear=False):
            with self.assertRaisesRegex(RuntimeError, "AETHER_BOOTSTRAP_TOKEN"):
                create_openrouter_app()

    async def test_router_factory_rejects_non_free_model_ids(self):
        with self.assertRaisesRegex(ValueError, "end in ':free'"):
            build_openrouter_free_router("test-key", model_id="nvidia/paid-model")

    async def test_router_factory_registers_all_requested_free_model_ids(self):
        router = build_openrouter_free_router("test-key")
        records = router._registry.eligible(router._policy)
        self.assertEqual(
            tuple(record.model_id for record in records),
            OPENROUTER_REQUESTED_FREE_MODELS,
        )
        self.assertEqual(len(router._providers), len(OPENROUTER_REQUESTED_FREE_MODELS))

    async def test_router_factory_does_not_make_network_calls_at_construction(self):
        router = build_openrouter_free_router("test-key")
        self.assertTrue(await router.health_check())


if __name__ == "__main__":
    unittest.main()

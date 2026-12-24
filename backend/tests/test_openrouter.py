import unittest

from backend.app.models.openrouter import (
    OpenRouterFreeQuotaClient,
    OpenRouterQuotaError,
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

    async def test_router_factory_rejects_non_free_model_ids(self):
        with self.assertRaisesRegex(ValueError, "end in ':free'"):
            build_openrouter_free_router("test-key", model_id="nvidia/paid-model")

    async def test_router_factory_does_not_make_network_calls_at_construction(self):
        router = build_openrouter_free_router("test-key")
        self.assertTrue(await router.health_check())


if __name__ == "__main__":
    unittest.main()

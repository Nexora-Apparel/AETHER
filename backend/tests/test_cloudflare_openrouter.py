import unittest
from datetime import datetime, timezone

from cloudflare.src.openrouter_runtime import (
    D1OpenRouterQuotaLedger,
    OPENROUTER_DAILY_CAP,
    OPENROUTER_MODELS,
    OPENROUTER_ENDPOINT,
    OpenRouterLiveProvider,
    KiloAnonymousFreeProvider,
    NVIDIANIMProvider,
    PollinationsLiveProvider,
    PollinationsImageProvider,
)


class FakeD1:
    def __init__(self):
        self.used = {}
        self.sql = []

    async def batch(self, statements):
        sql, params = statements[0]
        self.sql.append((sql, params))
        day, updated_at, cap = params
        current = self.used.get(day, 0)
        if current >= cap:
            return [{"meta": {"changes": 0}}]
        self.used[day] = current + 1
        return [{"meta": {"changes": 1}}]


class FakeTransport:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def post_json(self, url, headers, body):
        self.calls.append((url, headers, body))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def get_bytes(self, url, headers):
        self.calls.append((url, headers, None))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class OpenRouterLiveQuotaTests(unittest.IsolatedAsyncioTestCase):
    async def test_daily_budget_reserves_exactly_48_calls(self):
        database = FakeD1()
        ledger = D1OpenRouterQuotaLedger(database)
        now = datetime(2026, 12, 28, 23, 59, tzinfo=timezone.utc)
        results = [await ledger.reserve_request(now=now) for _ in range(OPENROUTER_DAILY_CAP + 2)]
        self.assertEqual(sum(results), 48)
        self.assertEqual(database.used["2026-12-28"], 48)
        sql = database.sql[0][0]
        self.assertIn("ON CONFLICT(budget_day)", sql)
        self.assertIn("requests_reserved < ?", sql)

    async def test_budget_resets_at_utc_midnight(self):
        database = FakeD1()
        ledger = D1OpenRouterQuotaLedger(database)
        before = datetime(2026, 12, 28, 23, 59, 59, tzinfo=timezone.utc)
        after = datetime(2026, 12, 29, 0, 0, 1, tzinfo=timezone.utc)
        for _ in range(48):
            self.assertTrue(await ledger.reserve_request(now=before))
        self.assertFalse(await ledger.reserve_request(now=before))
        self.assertTrue(await ledger.reserve_request(now=after))
        self.assertEqual(database.used["2026-12-29"], 1)

    async def test_models_are_attempted_in_priority_order_and_use_required_headers(self):
        database = FakeD1()
        transport = FakeTransport([
            (503, {"error": "model temporarily unavailable"}),
            (200, {"choices": [{"message": {"content": "answer"}}]}),
        ])
        provider = OpenRouterLiveProvider("secret", D1OpenRouterQuotaLedger(database), transport=transport)
        result = await provider.complete([{"role": "user", "content": "code"}], [])
        self.assertEqual(result.model, OPENROUTER_MODELS[1])
        self.assertEqual([call[2]["model"] for call in transport.calls], list(OPENROUTER_MODELS))
        self.assertEqual(transport.calls[0][0], OPENROUTER_ENDPOINT)
        self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer secret")
        self.assertEqual(transport.calls[0][1]["HTTP-Referer"], "https://workers.dev")
        self.assertEqual(transport.calls[0][1]["X-Title"], "AETHER")
        self.assertEqual(database.used[datetime.now(timezone.utc).date().isoformat()], 2)

    async def test_429_stops_openrouter_attempts_for_immediate_cloudflare_fallback(self):
        database = FakeD1()
        transport = FakeTransport([(429, {"error": "rate limited"}), (200, {"choices": []})])
        provider = OpenRouterLiveProvider("secret", D1OpenRouterQuotaLedger(database), transport=transport)
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertIsNone(result)
        self.assertEqual(len(transport.calls), 1)
        self.assertEqual(database.used[datetime.now(timezone.utc).date().isoformat()], 1)

    async def test_d1_cap_exhaustion_makes_no_provider_request(self):
        database = FakeD1()
        database.used[datetime.now(timezone.utc).date().isoformat()] = 48
        transport = FakeTransport([(200, {"choices": [{"message": {"content": "no"}}]})])
        provider = OpenRouterLiveProvider("secret", D1OpenRouterQuotaLedger(database), transport=transport)
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertIsNone(result)
        self.assertEqual(transport.calls, [])

    async def test_transport_errors_are_counted_and_fail_over_to_next_model(self):
        database = FakeD1()
        transport = FakeTransport([
            RuntimeError("network lost"),
            (200, {"choices": [{"message": {"content": "fallback"}}]}),
        ])
        provider = OpenRouterLiveProvider("secret", D1OpenRouterQuotaLedger(database), transport=transport)
        result = await provider.complete([{"role": "user", "content": "build"}], [])
        self.assertEqual(result.model, OPENROUTER_MODELS[1])
        self.assertEqual(database.used[datetime.now(timezone.utc).date().isoformat()], 2)

    async def test_provider_failures_emit_only_allowlisted_diagnostic_codes(self):
        cases = [
            ((401, {"error": "private provider body"}), "http_401"),
            ((402, {"error": "private provider body"}), "http_402"),
            ((429, {"error": "private provider body"}), "http_429"),
            ((503, {"error": "private provider body"}), "http_5xx"),
        ]
        for outcome, expected_code in cases:
            with self.subTest(expected_code=expected_code):
                events = []
                transport = FakeTransport([outcome])
                provider = OpenRouterLiveProvider(
                    "secret", D1OpenRouterQuotaLedger(FakeD1()),
                    transport=transport,
                    diagnostic=lambda *event: events.append(event),
                )
                await provider.complete([{"role": "user", "content": "private prompt"}], [])
                self.assertIn(("openrouter", "response", expected_code), events)
                self.assertNotIn("private provider body", repr(events))
                self.assertNotIn("private prompt", repr(events))

    async def test_transport_failure_emits_network_code_and_tries_next_model(self):
        events = []
        transport = FakeTransport([
            RuntimeError("do not log this exception"),
            (200, {"choices": [{"message": {"content": "answer"}}]}),
        ])
        provider = OpenRouterLiveProvider(
            "secret", D1OpenRouterQuotaLedger(FakeD1()),
            transport=transport,
            diagnostic=lambda *event: events.append(event),
        )
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(result.model, OPENROUTER_MODELS[1])
        self.assertIn(("openrouter", "transport", "network_error"), events)
        self.assertNotIn("do not log this exception", repr(events))

    async def test_quota_database_error_is_reported_without_provider_request(self):
        class BrokenD1:
            async def batch(self, statements):
                raise RuntimeError("sensitive database detail")

        events = []
        transport = FakeTransport([(200, {"choices": [{"message": {"content": "unused"}}]})])
        provider = OpenRouterLiveProvider(
            "secret", D1OpenRouterQuotaLedger(BrokenD1()),
            transport=transport,
            diagnostic=lambda *event: events.append(event),
        )
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertIsNone(result)
        self.assertEqual(events, [("openrouter", "quota", "quota_database_error")])
        self.assertEqual(transport.calls, [])

    async def test_quota_exhaustion_emits_diagnostic_without_transport(self):
        events = []
        database = FakeD1()
        database.used[datetime.now(timezone.utc).date().isoformat()] = 48
        transport = FakeTransport([])
        provider = OpenRouterLiveProvider(
            "secret", D1OpenRouterQuotaLedger(database),
            transport=transport,
            diagnostic=lambda *event: events.append(event),
        )
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertIsNone(result)
        self.assertEqual(events, [("openrouter", "quota", "daily_cap_exhausted")])
        self.assertEqual(transport.calls, [])

    async def test_pollinations_is_only_invoked_with_explicit_secret(self):
        transport = FakeTransport([(200, {"choices": [{"message": {"content": "fallback"}}]})])
        provider = PollinationsLiveProvider("user-authorized-secret", transport=transport)
        result = await provider.complete([{"role": "user", "content": "hi"}], [])
        self.assertEqual(result.provider, "pollinations")
        self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer user-authorized-secret")

    async def test_pollinations_can_pin_qwen_coder_for_self_improvement(self):
        transport = FakeTransport([(200, {"choices": [{"message": {"content": "patch"}}]})])
        provider = PollinationsLiveProvider(
            "user-authorized-secret", model="qwen-coder", transport=transport
        )
        result = await provider.complete([{"role": "user", "content": "patch"}], [])
        self.assertEqual(result.provider, "pollinations")
        self.assertEqual(transport.calls[0][2]["model"], "qwen-coder")

    def test_pollinations_rejects_unapproved_model_override(self):
        with self.assertRaises(ValueError):
            PollinationsLiveProvider("secret", model="small-mini-model")

    async def test_pollinations_image_uses_bearer_secret_server_side(self):
        transport = FakeTransport([(200, b"image-bytes", "image/png")])
        provider = PollinationsImageProvider("user-authorized-secret", transport=transport)
        result = await provider.generate("a blue mountain")
        self.assertEqual(result, (b"image-bytes", "image/png"))
        url, headers, _ = transport.calls[0]
        self.assertTrue(url.startswith("https://gen.pollinations.ai/image/"))
        self.assertEqual(headers["Authorization"], "Bearer user-authorized-secret")
        self.assertEqual(headers["Accept"], "image/*")

    async def test_pollinations_image_rejects_non_image_responses(self):
        events = []
        transport = FakeTransport([(200, b"not-an-image", "application/json")])
        provider = PollinationsImageProvider("secret", transport=transport, diagnostic=lambda *event: events.append(event))
        self.assertIsNone(await provider.generate("test prompt"))
        self.assertEqual(events, [("pollinations", "response", "invalid_response")])



class KiloAnonymousFreeProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_anonymous_free_router_without_authorization_header(self):
        transport = FakeTransport([
            (200, {"model": "nvidia/nemotron-3.5-super-vl:free",
                   "choices": [{"message": {"content": "free answer"}}]})
        ])
        events = []
        provider = KiloAnonymousFreeProvider(
            transport=transport, diagnostic=lambda *event: events.append(event)
        )
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertEqual(result.provider, "kilo")
        self.assertEqual(result.model, "nvidia/nemotron-3.5-super-vl:free")
        self.assertEqual(transport.calls[0][0], KiloAnonymousFreeProvider.endpoint)
        self.assertEqual(transport.calls[0][2]["model"], "kilo-auto/free")
        self.assertNotIn("Authorization", transport.calls[0][1])
        self.assertEqual(events, [])

    async def test_kilo_429_returns_none_for_cloudflare_failover(self):
        transport = FakeTransport([(429, {"error": "rate limited"})])
        events = []
        provider = KiloAnonymousFreeProvider(
            transport=transport, diagnostic=lambda *event: events.append(event)
        )
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertIsNone(result)
        self.assertEqual(events, [("kilo", "response", "http_429")])

    async def test_kilo_network_failure_is_safely_reported(self):
        transport = FakeTransport([RuntimeError("private transport detail")])
        events = []
        provider = KiloAnonymousFreeProvider(
            transport=transport, diagnostic=lambda *event: events.append(event)
        )
        result = await provider.complete([{"role": "user", "content": "private prompt"}], [])
        self.assertIsNone(result)
        self.assertEqual(events, [
            ("kilo", "transport", "network_error"),
            ("kilo", "transport", "network_error"),
        ])
        self.assertEqual(len(transport.calls), 2)
        self.assertNotIn("private", repr(events))


class NVIDIANIMProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_bearer_key_and_allowed_models(self):
        transport = FakeTransport([
            (503, {"error": "temporarily unavailable"}),
            (200, {"model": "moonshotai/kimi-k3.1-pro", "choices": [{"message": {"content": "answer"}}]}),
        ])
        provider = NVIDIANIMProvider("trial-secret", transport=transport, diagnostic=lambda *event: None)
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertEqual(result.provider, "nvidia")
        self.assertEqual(result.model, "moonshotai/kimi-k3.1-pro")
        self.assertEqual(transport.calls[0][0], NVIDIANIMProvider.endpoint)
        self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer trial-secret")
        self.assertEqual([call[2]["model"] for call in transport.calls], list(NVIDIANIMProvider.models))

    async def test_429_stops_retries_for_cloudflare_failover(self):
        events = []
        transport = FakeTransport([(429, {"error": "rate limited"})])
        provider = NVIDIANIMProvider("trial-secret", transport=transport, diagnostic=lambda *event: events.append(event))
        result = await provider.complete([{"role": "user", "content": "private prompt"}], [])
        self.assertIsNone(result)
        self.assertEqual(events, [("nvidia", "response", "http_429")])
        self.assertEqual(len(transport.calls), 1)
        self.assertNotIn("private prompt", repr(events))

    async def test_auth_and_credit_errors_do_not_retry(self):
        for status in (401, 402, 403):
            with self.subTest(status=status):
                transport = FakeTransport([(status, {"error": "private response"})])
                provider = NVIDIANIMProvider("trial-secret", transport=transport, diagnostic=lambda *event: None)
                self.assertIsNone(await provider.complete([{"role": "user", "content": "hi"}], []))
                self.assertEqual(len(transport.calls), 1)


if __name__ == "__main__":
    unittest.main()

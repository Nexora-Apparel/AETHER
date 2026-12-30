from __future__ import annotations

import unittest

from cloudflare.src.openrouter_runtime import KiloAnonymousFreeProvider


class SequenceTransport:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    async def post_json(self, url, headers, body):
        self.calls.append((url, headers, body))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class KiloTransientRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_retries_one_transient_5xx_then_succeeds_without_credentials(self):
        transport = SequenceTransport([
            (503, {}),
            (200, {"model": "kilo-auto/free", "choices": [{"message": {"content": "ok"}}]}),
        ])
        provider = KiloAnonymousFreeProvider(transport=transport)
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "kilo")
        self.assertEqual(len(transport.calls), 2)
        self.assertNotIn("Authorization", transport.calls[0][1])

    async def test_retries_one_network_failure_then_succeeds(self):
        transport = SequenceTransport([
            RuntimeError("network unavailable"),
            (200, {"choices": [{"message": {"content": "ok"}}]}),
        ])
        result = await KiloAnonymousFreeProvider(transport=transport).complete(
            [{"role": "user", "content": "hello"}], []
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(transport.calls), 2)

    async def test_does_not_retry_rate_limit(self):
        transport = SequenceTransport([(429, {})])
        provider = KiloAnonymousFreeProvider(transport=transport)
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertIsNone(result)
        self.assertEqual(provider.last_failure_reason, "rate_limited")
        self.assertEqual(len(transport.calls), 1)

    async def test_does_not_retry_permanent_client_error(self):
        transport = SequenceTransport([(401, {})])
        provider = KiloAnonymousFreeProvider(transport=transport)
        result = await provider.complete([{"role": "user", "content": "hello"}], [])
        self.assertIsNone(result)
        self.assertEqual(provider.last_failure_reason, "request_rejected")
        self.assertEqual(len(transport.calls), 1)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from cloudflare.src.openrouter_runtime import GroqLiveProvider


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


class GroqProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_uses_only_the_selected_gpt_oss_120b_model_and_supports_tools(self):
        transport = SequenceTransport([
            (200, {"model": "openai/gpt-oss-120b", "choices": [{"message": {"content": "ready"}}]}),
        ])
        result = await GroqLiveProvider("test-secret", transport=transport).complete(
            [{"role": "user", "content": "hello"}],
            [{"type": "function", "function": {"name": "calculator", "parameters": {"type": "object"}}}],
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "groq")
        self.assertEqual(result.model, "openai/gpt-oss-120b")
        self.assertEqual(len(transport.calls), 1)
        url, headers, body = transport.calls[0]
        self.assertEqual(url, "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer test-secret")
        self.assertEqual(body["model"], "openai/gpt-oss-120b")
        self.assertEqual(body["max_completion_tokens"], 1024)
        self.assertEqual(body["tool_choice"], "auto")
        self.assertFalse(body["parallel_tool_calls"])

    async def test_rate_limit_is_not_retried(self):
        transport = SequenceTransport([(429, {})])
        diagnostics = []
        result = await GroqLiveProvider(
            "test-secret", transport=transport,
            diagnostic=lambda *args: diagnostics.append(args),
        ).complete([{"role": "user", "content": "hello"}], [])
        self.assertIsNone(result)
        self.assertEqual(len(transport.calls), 1)
        self.assertIn(("groq", "response", "http_429"), diagnostics)

    async def test_auth_and_payment_errors_fail_closed_without_retry(self):
        for status, code in ((401, "http_401"), (402, "http_402"), (403, "http_403")):
            with self.subTest(status=status):
                transport = SequenceTransport([(status, {})])
                diagnostics = []
                result = await GroqLiveProvider(
                    "test-secret", transport=transport,
                    diagnostic=lambda *args: diagnostics.append(args),
                ).complete([{"role": "user", "content": "hello"}], [])
                self.assertIsNone(result)
                self.assertEqual(len(transport.calls), 1)
                self.assertIn(("groq", "response", code), diagnostics)

    async def test_network_error_and_empty_choices_return_no_result(self):
        for outcome in (RuntimeError("offline"), (200, {"choices": []})):
            with self.subTest(outcome=type(outcome).__name__):
                transport = SequenceTransport([outcome])
                result = await GroqLiveProvider("test-secret", transport=transport).complete(
                    [{"role": "user", "content": "hello"}], []
                )
                self.assertIsNone(result)
                self.assertEqual(len(transport.calls), 1)

    async def test_malformed_success_payload_is_rejected_for_auto_fallback(self):
        malformed_payloads = (
            {"choices": [{"message": {}}]},
            {"choices": [{"message": {"content": "   "}}]},
            {"choices": [None]},
            {"choices": [{"message": None}]},
        )
        for payload in malformed_payloads:
            with self.subTest(payload=payload):
                transport = SequenceTransport([(200, payload)])
                diagnostics = []
                result = await GroqLiveProvider(
                    "test-secret", transport=transport,
                    diagnostic=lambda *args: diagnostics.append(args),
                ).complete([{"role": "user", "content": "hello"}], [])
                self.assertIsNone(result)
                self.assertEqual(len(transport.calls), 1)
                self.assertIn(("groq", "response", "invalid_response"), diagnostics)

    async def test_tool_call_only_completion_is_usable(self):
        transport = SequenceTransport([(
            200,
            {"choices": [{"message": {
                "content": None,
                "tool_calls": [{"id": "call-1", "type": "function",
                                "function": {"name": "calculator", "arguments": "{}"}}],
            }}]},
        )])
        result = await GroqLiveProvider("test-secret", transport=transport).complete(
            [{"role": "user", "content": "calculate 1+1"}], []
        )
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "groq")


if __name__ == "__main__":
    unittest.main()

import unittest

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelProviderError,
    ProviderErrorKind,
    ModelRequest,
    TextPart,
    ToolCall,
    ToolDefinition,
)
from backend.app.models.openai_compatible import OpenAICompatibleChatProvider


class FakeTransport:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def post_json(self, url, headers, payload, timeout_seconds):
        self.calls.append((url, headers, payload, timeout_seconds))
        return self.response


class OpenAICompatibleTests(unittest.IsolatedAsyncioTestCase):
    async def test_text_response_mapping_and_secret_header(self):
        transport = FakeTransport({
            "id": "resp-1",
            "model": "demo-model",
            "choices": [{"message": {"role": "assistant", "content": "hello"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 2},
        })
        provider = OpenAICompatibleChatProvider(
            base_url="https://api.example.test/v1",
            api_key="test-secret",
            transport=transport,
        )
        request = ModelRequest(
            model="demo-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hi"),)),),
            data_class="public",
        )
        response = await provider.generate(request)
        self.assertEqual(response.finish_reason, FinishReason.STOP)
        self.assertEqual(response.message.content[0].text, "hello")
        self.assertEqual(response.usage.input_tokens, 4)
        self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer test-secret")

    async def test_localhost_endpoint_supports_no_api_key(self):
        transport = FakeTransport({
            "id": "local-1",
            "model": "local-model",
            "choices": [{"message": {"role": "assistant", "content": "local"}, "finish_reason": "stop"}],
        })
        provider = OpenAICompatibleChatProvider(
            base_url="http://127.0.0.1:8080/v1",
            transport=transport,
        )
        self.assertTrue(await provider.health_check())
        response = await provider.generate(ModelRequest(
            model="local-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
        ))
        self.assertEqual(response.message.content[0].text, "local")
        self.assertNotIn("Authorization", transport.calls[0][1])

    async def test_remote_endpoint_rejects_confidential_data_by_default(self):
        transport = FakeTransport({})
        provider = OpenAICompatibleChatProvider(
            base_url="https://api.example.test/v1",
            api_key="test-key",
            transport=transport,
        )
        request = ModelRequest(
            model="remote-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("private content"),)),),
            data_class="confidential",
        )
        with self.assertRaises(ModelProviderError) as caught:
            await provider.generate(request)
        self.assertEqual(caught.exception.kind, ProviderErrorKind.POLICY)
        self.assertEqual(transport.calls, [])

    async def test_remote_endpoint_requires_api_key(self):
        with self.assertRaisesRegex(ValueError, "require an API key"):
            OpenAICompatibleChatProvider(
                base_url="https://api.example.test/v1"
            )

    async def test_tool_call_response_mapping(self):
        transport = FakeTransport({
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": "call-1",
                        "function": {"name": "lookup", "arguments": "{\"query\":\"weather\"}"},
                    }],
                },
                "finish_reason": "tool_calls",
            }],
        })
        provider = OpenAICompatibleChatProvider(
            base_url="https://api.example.test/v1",
            api_key="x",
            transport=transport,
        )
        request = ModelRequest(
            model="demo",
            messages=(ModelMessage(MessageRole.USER, (TextPart("lookup"),)),),
            tools=(ToolDefinition("lookup", "Search", {"type": "object"}),),
            data_class="public",
        )
        response = await provider.generate(request)
        self.assertEqual(response.finish_reason, FinishReason.TOOL_CALLS)
        self.assertEqual(response.tool_calls[0].arguments["query"], "weather")

    async def test_serializes_assistant_tool_call_and_tool_result_history(self):
        transport = FakeTransport({
            "choices": [{
                "message": {"role": "assistant", "content": "done"},
                "finish_reason": "stop",
            }],
        })
        provider = OpenAICompatibleChatProvider(
            base_url="https://api.example.test/v1",
            api_key="x",
            transport=transport,
        )
        request = ModelRequest(
            model="demo",
            messages=(
                ModelMessage(
                    MessageRole.ASSISTANT,
                    (),
                    tool_calls=(ToolCall("call-9", "lookup", {"query": "status"}),),
                ),
                ModelMessage(
                    MessageRole.TOOL,
                    (TextPart("ready"),),
                    name="lookup",
                    tool_call_id="call-9",
                ),
            ),
            data_class="public",
        )
        await provider.generate(request)
        messages = transport.calls[0][2]["messages"]
        self.assertIsNone(messages[0]["content"])
        self.assertEqual(messages[0]["tool_calls"][0]["id"], "call-9")
        self.assertEqual(
            messages[0]["tool_calls"][0]["function"]["arguments"],
            '{"query":"status"}',
        )
        self.assertEqual(messages[1]["tool_call_id"], "call-9")
        self.assertEqual(messages[1]["role"], "tool")

    async def test_rejects_non_https_remote_endpoint(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleChatProvider(base_url="http://api.example.test", api_key="x")

    async def test_transport_error_is_normalized_without_secret_leak(self):
        class BrokenTransport:
            async def post_json(self, *args, **kwargs):
                raise RuntimeError("Authorization: Bearer super-secret")
        provider = OpenAICompatibleChatProvider(
            base_url="https://api.example.test",
            api_key="super-secret",
            transport=BrokenTransport(),
        )
        request = ModelRequest(
            model="demo",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hi"),)),),
        )
        with self.assertRaises(ModelProviderError) as caught:
            await provider.generate(request)
        self.assertNotIn("super-secret", str(caught.exception))


if __name__ == "__main__":
    unittest.main()

import asyncio
import unittest

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelRequest,
    TextPart,
)
from backend.app.models.mock_provider import MockModelProvider


class MockProviderTests(unittest.TestCase):
    def test_generates_deterministic_response_without_network(self):
        provider = MockModelProvider("offline result")
        request = ModelRequest(
            model="mock-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
        )
        response = asyncio.run(provider.generate(request))
        self.assertEqual(response.provider, "mock")
        self.assertEqual(response.finish_reason, FinishReason.STOP)
        self.assertEqual(response.message.content[0].text, "offline result")
        self.assertEqual(len(provider.requests), 1)

    def test_health_check_is_available_offline(self):
        self.assertTrue(asyncio.run(MockModelProvider().health_check()))


if __name__ == "__main__":
    unittest.main()

import unittest

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelRequest,
    TextPart,
    ToolDefinition,
    validate_request_shape,
)


class ModelContractTests(unittest.TestCase):
    def test_accepts_minimal_request(self):
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(
                    role=MessageRole.USER,
                    content=(TextPart("hello"),),
                ),
            ),
        )
        validate_request_shape(request)

    def test_rejects_duplicate_tool_names(self):
        tool = ToolDefinition("lookup", "Look up data", {"type": "object"})
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(MessageRole.USER, (TextPart("find it"),)),
            ),
            tools=(tool, tool),
        )
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_request_shape(request)

    def test_rejects_non_positive_output_limit(self):
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(MessageRole.USER, (TextPart("hello"),)),
            ),
            max_output_tokens=0,
        )
        with self.assertRaisesRegex(ValueError, "positive"):
            validate_request_shape(request)

    def test_finish_reason_has_tool_call_state(self):
        self.assertEqual(FinishReason.TOOL_CALLS.value, "tool_calls")


if __name__ == "__main__":
    unittest.main()

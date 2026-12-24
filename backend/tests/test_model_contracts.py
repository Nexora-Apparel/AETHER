import unittest

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelRequest,
    TextPart,
    ToolCall,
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
            messages=(ModelMessage(MessageRole.USER, (TextPart("find it"),)),),
            tools=(tool, tool),
        )
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_request_shape(request)

    def test_rejects_non_positive_output_limit(self):
        request = ModelRequest(
            model="test-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            max_output_tokens=0,
        )
        with self.assertRaisesRegex(ValueError, "positive"):
            validate_request_shape(request)

    def test_rejects_unknown_data_classification(self):
        request = ModelRequest(
            model="test-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            data_class="publicly_safe",
        )
        with self.assertRaisesRegex(ValueError, "data_class"):
            validate_request_shape(request)

    def test_rejects_secret_classified_model_input(self):
        request = ModelRequest(
            model="test-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("sensitive"),)),),
            data_class="secret",
        )
        with self.assertRaisesRegex(ValueError, "secrets are not model input"):
            validate_request_shape(request)

    def test_finish_reason_has_tool_call_state(self):
        self.assertEqual(FinishReason.TOOL_CALLS.value, "tool_calls")

    def test_preserves_assistant_tool_calls_for_follow_up_turn(self):
        call = ToolCall("call-1", "lookup", {"query": "status"})
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(MessageRole.ASSISTANT, (), tool_calls=(call,)),
                ModelMessage(
                    MessageRole.TOOL,
                    (TextPart("ready"),),
                    name="lookup",
                    tool_call_id="call-1",
                ),
            ),
        )
        validate_request_shape(request)
        self.assertEqual(request.messages[0].tool_calls[0].arguments["query"], "status")

    def test_rejects_tool_result_without_call_id(self):
        request = ModelRequest(
            model="test-model",
            messages=(ModelMessage(MessageRole.TOOL, (TextPart("result"),)),),
        )
        with self.assertRaisesRegex(ValueError, "tool_call_id"):
            validate_request_shape(request)

    def test_rejects_tool_calls_on_user_message(self):
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(
                    MessageRole.USER,
                    (TextPart("hello"),),
                    tool_calls=(ToolCall("call-1", "lookup", {}),),
                ),
            ),
        )
        with self.assertRaisesRegex(ValueError, "assistant"):
            validate_request_shape(request)

    def test_rejects_duplicate_call_ids_in_one_message(self):
        call = ToolCall("call-1", "lookup", {})
        request = ModelRequest(
            model="test-model",
            messages=(
                ModelMessage(MessageRole.ASSISTANT, (), tool_calls=(call, call)),
            ),
        )
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_request_shape(request)


if __name__ == "__main__":
    unittest.main()

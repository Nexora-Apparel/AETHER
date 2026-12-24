import unittest

from backend.app.models.contracts import (
    ImagePart,
    MessageRole,
    ModelMessage,
    TextPart,
    ToolCall,
)
from backend.app.orchestration.serialization import (
    ConversationSerializationError,
    deserialize_messages,
    serialize_messages,
)


class ConversationSerializationTests(unittest.TestCase):
    def test_round_trip_preserves_text_images_tool_calls_and_results(self):
        messages = (
            ModelMessage(MessageRole.USER, (TextPart("inspect this"), ImagePart("https://example.test/a.png", "image/png"))),
            ModelMessage(
                MessageRole.ASSISTANT,
                (),
                tool_calls=(ToolCall("call-1", "lookup", {"query": "status"}),),
            ),
            ModelMessage(
                MessageRole.TOOL,
                (TextPart("ready"),),
                name="lookup",
                tool_call_id="call-1",
            ),
            ModelMessage(MessageRole.ASSISTANT, (TextPart("It is ready."),)),
        )
        restored = deserialize_messages(serialize_messages(messages))
        self.assertEqual(restored, messages)

    def test_rejects_unknown_message_fields(self):
        with self.assertRaises(ConversationSerializationError):
            deserialize_messages([
                {"role": "user", "content": [], "unexpected": "field"}
            ])

    def test_rejects_non_string_tool_call_identifiers(self):
        with self.assertRaises(ConversationSerializationError):
            deserialize_messages([{
                "role": "assistant",
                "content": [],
                "tool_calls": [{
                    "call_id": 123,
                    "name": "lookup",
                    "arguments": {},
                }],
            }])

    def test_rejects_tool_result_without_call_id(self):
        with self.assertRaises(ConversationSerializationError):
            deserialize_messages([{
                "role": "tool",
                "content": [{"type": "text", "text": "result"}],
            }])

    def test_enforces_message_count_limit(self):
        too_many = tuple(
            ModelMessage(MessageRole.USER, (TextPart("x"),))
            for _ in range(501)
        )
        with self.assertRaises(ConversationSerializationError):
            serialize_messages(too_many)
        with self.assertRaises(ConversationSerializationError):
            deserialize_messages([{"role": "user", "content": []}] * 501)


if __name__ == "__main__":
    unittest.main()

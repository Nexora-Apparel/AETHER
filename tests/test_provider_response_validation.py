import unittest

from openrouter_runtime import is_usable_chat_completion


class ProviderResponseValidationTests(unittest.TestCase):
    def test_accepts_nonempty_assistant_text(self):
        self.assertTrue(is_usable_chat_completion({"choices": [{"message": {"content": "ready"}}]}))

    def test_rejects_empty_or_malformed_choices(self):
        for payload in (
            None,
            {},
            {"choices": []},
            {"choices": [None]},
            {"choices": [{"message": None}]},
            {"choices": [{"message": {}}]},
            {"choices": [{"message": {"content": "  "}}]},
        ):
            with self.subTest(payload=payload):
                self.assertFalse(is_usable_chat_completion(payload))

    def test_accepts_structurally_valid_tool_call(self):
        payload = {"choices": [{"message": {"tool_calls": [{
            "id": "call-1", "type": "function",
            "function": {"name": "calculator_calculate", "arguments": "{\\"expression\\":\\"1+1\\"}"},
        }]}}]}
        self.assertTrue(is_usable_chat_completion(payload))

    def test_rejects_malformed_tool_calls_even_with_content(self):
        for calls in (
            [None],
            [{"id": "", "function": {"name": "calculator_calculate", "arguments": "{}"}}],
            [{"id": "call-1", "function": {"name": "", "arguments": "{}"}}],
            [{"id": "call-1", "function": {"name": "calculator_calculate", "arguments": "not-json"}}],
            [{"id": "call-1", "function": {"name": "calculator_calculate", "arguments": "[]"}}],
        ):
            with self.subTest(calls=calls):
                payload = {"choices": [{"message": {"content": "text", "tool_calls": calls}}]}
                self.assertFalse(is_usable_chat_completion(payload))


if __name__ == "__main__":
    unittest.main()

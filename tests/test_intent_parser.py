from __future__ import annotations

import unittest

from cloudflare.src.intent_parser import parse_user_intent


class IntentParserTests(unittest.TestCase):
    def test_explicit_background_task_request_is_only_a_hint(self):
        result = parse_user_intent("Please queue this coding plan as a background task")
        self.assertEqual(result["kind"], "queue_task")
        self.assertTrue(result["explicit"])
        self.assertIn("coding plan", result["title"])

    def test_task_slash_command_is_explicit(self):
        result = parse_user_intent("/task audit the repository")
        self.assertEqual(result["kind"], "queue_task")
        self.assertTrue(result["explicit"])
        self.assertEqual(result["title"], "audit the repository")

    def test_casual_chat_never_suggests_queueing(self):
        for message in ("Hi", "Are you active?", "What can you do.", "Hello there"):
            self.assertEqual(
                parse_user_intent(message),
                {"kind": "conversation", "explicit": False},
            )

    def test_background_phrase_is_explicit(self):
        self.assertEqual(
            parse_user_intent("Run this in the background"),
            {"kind": "queue_task", "explicit": True, "title": "Run this in the background"},
        )

    def test_goal_status_request_normalizes_completed_alias(self):
        result = parse_user_intent("Mark goal durable_memory done")
        self.assertEqual(result, {
            "kind": "goal_update", "explicit": True,
            "goal_id": "durable_memory", "status": "completed",
        })

    def test_remember_request_is_classified_without_saving(self):
        result = parse_user_intent("Remember that I prefer short summaries")
        self.assertEqual(result, {"kind": "save_memory", "explicit": True})

    def test_ordinary_conversation_does_not_suggest_mutation(self):
        self.assertEqual(
            parse_user_intent("What is the difference between memory and context?"),
            {"kind": "conversation", "explicit": False},
        )

    def test_non_text_input_is_rejected(self):
        with self.assertRaises(TypeError):
            parse_user_intent(None)


if __name__ == "__main__":
    unittest.main()

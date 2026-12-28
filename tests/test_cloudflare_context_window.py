from __future__ import annotations

import unittest

from cloudflare.src.context_window import build_bounded_context


class BoundedContextTests(unittest.TestCase):
    def test_preserves_memory_and_current_request_when_old_history_is_trimmed(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "system", "content": "durable personal memory"},
            {"role": "system", "content": "conversation summary"},
            *[
                {"role": "user" if index % 2 == 0 else "assistant", "content": f"old-{index}"}
                for index in range(8)
            ],
            {"role": "user", "content": "current request"},
        ]
        result = build_bounded_context(
            messages, protected_prefix_count=3, max_messages=6, max_chars=1000
        )
        self.assertEqual(result[:3], messages[:3])
        self.assertEqual(result[-1]["content"], "current request")
        self.assertEqual(len(result), 6)
        self.assertEqual(result[3]["content"], "old-6")

    def test_clips_large_memory_before_dropping_recent_history(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "system", "content": "M" * 200},
            {"role": "user", "content": "recent history"},
            {"role": "user", "content": "current"},
        ]
        result = build_bounded_context(
            messages, protected_prefix_count=2, max_messages=4,
            max_chars=100, memory_chars=20,
        )
        self.assertIn("[memory note trimmed]", result[1]["content"])
        self.assertEqual(result[-2]["content"], "recent history")
        self.assertEqual(result[-1]["content"], "current")

    def test_rejects_invalid_context_roles_and_limits(self):
        with self.assertRaises(ValueError):
            build_bounded_context(
                [{"role": "system", "content": "s"}, {"role": "tool", "content": "x"}],
                protected_prefix_count=1,
            )
        with self.assertRaises(ValueError):
            build_bounded_context(
                [{"role": "system", "content": "s"}, {"role": "user", "content": "x"}],
                protected_prefix_count=2,
            )


if __name__ == "__main__":
    unittest.main()

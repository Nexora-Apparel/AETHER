from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class AssistantWorkflowIntegrationTests(unittest.TestCase):
    def test_latest_schema_is_required_before_worker_reports_ready(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        migration = (ROOT / "cloudflare/migrations/0009_assistant_workflow.sql").read_text()
        self.assertIn("0009_assistant_workflow", source)
        self.assertIn("CREATE TABLE IF NOT EXISTS project_goals", migration)
        self.assertIn("PRIMARY KEY (owner_id, goal_id)", migration)

    def test_goal_catalog_mirrors_the_seven_strategic_goals(self):
        source = (ROOT / "cloudflare/src/goal_repository.py").read_text()
        goals = (ROOT / "GOALS.md").read_text()
        for goal_id in (
            "natural_conversation", "structured_execution", "durable_memory",
            "background_work", "safe_plugins", "project_tracking", "user_control",
        ):
            self.assertIn(goal_id, source)
        self.assertIn("Runtime progress synchronization", goals)
        self.assertIn("owner-scoped Cloudflare D1", goals)

    def test_context_response_does_not_expose_task_instruction_or_result(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        start = source.index('@app.post("/v1/assistant/context")')
        end = source.index('@app.post("/v1/assistant/turn")', start)
        endpoint = source[start:end]
        self.assertIn("task.task_id", endpoint)
        self.assertIn("task.title", endpoint)
        self.assertNotIn("get_input(", endpoint)
        self.assertNotIn("get_result(", endpoint)
        self.assertNotIn("instruction_ciphertext", endpoint)
        self.assertNotIn("result_ciphertext", endpoint)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ClaudeWorkflowContractTests(unittest.TestCase):
    def test_worker_exposes_authenticated_context_and_encrypted_turn_persistence(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('@app.post("/v1/assistant/context")', source)
        self.assertIn('@app.post("/v1/assistant/turn")', source)
        self.assertIn('@app.post("/v1/assistant/summary")', source)
        self.assertIn("save_memory_for_owner(", source)
        self.assertIn("get_personal_memory_for_owner", source)
        self.assertIn("messages_for_owner", source)
        self.assertIn("save_turn(", source)
        self.assertIn("get_for_owner(", source)

    def test_goals_and_plugins_are_owner_scoped_and_versioned(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('@app.get("/v1/goals")', source)
        self.assertIn('@app.post("/v1/goals/{goal_id}/status")', source)
        self.assertIn("expected_version=payload.expected_version", source)
        self.assertIn('@app.get("/v1/plugins")', source)
        self.assertIn('@app.put("/v1/plugins/{plugin_id}")', source)
        self.assertIn("D1PluginRepository", source)
        self.assertIn("consume_approval(", source)

    def test_claude_tool_calls_are_manifest_gated_and_owner_confirmed(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("toolChoice: \"auto\"", script)
        self.assertIn("parallelToolCalls: false", script)
        self.assertIn("aether_queue_task", script)
        self.assertIn("aether_cancel_task", script)
        self.assertIn("aether_resume_task", script)
        self.assertIn("aether_get_task_result", script)
        self.assertIn("Full instruction:", script)
        self.assertIn("aether_update_goal", script)
        self.assertIn("aether_save_memory", script)
        self.assertIn("aether_update_conversation_summary", script)
        self.assertIn("aether_set_plugin_enabled", script)
        self.assertIn("window.confirm(", script)
        self.assertIn("/v1/plugins/", script)
        self.assertIn("state.changed", script)

    def test_consent_discloses_d1_context_sent_to_puter(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("saved memory, goal progress, task summaries and registered plugin metadata", script)
        self.assertIn("sent to Puter/Claude", script)
        self.assertIn("saved in AETHER's encrypted D1 chat history", script)

    def test_headless_worker_still_uses_cloudflare_text_artifact_runner(self):
        source = (ROOT / "cloudflare/src/task_worker.py").read_text()
        self.assertIn("encrypted text artifact", source)
        self.assertIn("MODEL_ID = \"@cf/zai-org/glm-4.7-flash\"", source)
        self.assertIn("You do not have access to external websites", source)


if __name__ == "__main__":
    unittest.main()

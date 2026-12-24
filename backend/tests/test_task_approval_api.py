import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.models.contracts import MessageRole, ModelMessage, TextPart, ToolCall
from backend.app.persistence.sqlite_approvals import ApprovalStatus
from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key
from backend.app.tasks.state import TaskStatus


class TaskApprovalApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "api.sqlite3"
        self.bootstrap_token = "b" * 48
        self.checkpoint_key = generate_checkpoint_key()
        self.app = create_app(
            database_path=self.database,
            bootstrap_token=self.bootstrap_token,
            checkpoint_key=self.checkpoint_key,
        )
        self.client = TestClient(self.app)
        bootstrap = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(bootstrap.status_code, 201, bootstrap.text)
        login = self.client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        self.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        self.owner_id = login.json()["user"]["user_id"]

    def tearDown(self):
        self.client.close()
        self.temp_dir.cleanup()

    def create_waiting_approval(self):
        created = self.client.post(
            "/v1/tasks", headers=self.headers, json={"title": "Publish draft"}
        )
        self.assertEqual(created.status_code, 201, created.text)
        task_id = created.json()["task_id"]
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.PLANNING, owner_id=self.owner_id, expected_version=0,
        )
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.RUNNING, owner_id=self.owner_id, expected_version=1,
        )
        owner_id = self.owner_id
        messages = (
            ModelMessage(MessageRole.USER, (TextPart("Publish this draft"),)),
            ModelMessage(
                MessageRole.ASSISTANT,
                (),
                tool_calls=(ToolCall("call-approve", "publish", {"content": "draft text"}),),
            ),
        )
        self.app.state.checkpoints.save(
            task_id,
            owner_id=owner_id,
            model="test-model",
            messages=messages,
            pending_tool_call_id="call-approve",
        )
        approval = self.app.state.approvals.request(
            task_id,
            owner_id=owner_id,
            tool_name="publish",
            call_id="call-approve",
            arguments={"content": "draft text"},
        )
        waiting = self.app.state.tasks.transition(
            task_id, TaskStatus.WAITING_FOR_APPROVAL,
            owner_id=owner_id, expected_version=2,
        )
        return task_id, owner_id, approval, waiting

    def test_approval_list_shows_exact_pending_action_and_approve_requeues_task(self):
        task_id, owner_id, approval, waiting = self.create_waiting_approval()
        listed = self.client.get(
            f"/v1/tasks/{task_id}/approvals", headers=self.headers
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        item = listed.json()["items"][0]
        self.assertEqual(item["approval_id"], approval.approval_id)
        self.assertEqual(item["tool_name"], "publish")
        self.assertEqual(item["arguments"], {"content": "draft text"})

        approved = self.client.post(
            f"/v1/tasks/{task_id}/approvals/{approval.approval_id}/approve",
            headers=self.headers,
            json={"expected_version": waiting.version},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["approval"]["status"], "approved")
        self.assertEqual(approved.json()["task"]["status"], "queued")
        self.assertEqual(
            self.app.state.approvals.get(approval.approval_id, owner_id=owner_id).status,
            ApprovalStatus.APPROVED,
        )

    def test_rejecting_action_pauses_task_and_prevents_reuse(self):
        task_id, owner_id, approval, waiting = self.create_waiting_approval()
        rejected = self.client.post(
            f"/v1/tasks/{task_id}/approvals/{approval.approval_id}/reject",
            headers=self.headers,
            json={"expected_version": waiting.version},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["task"]["status"], "cancelled")
        self.assertEqual(
            self.app.state.approvals.get(approval.approval_id, owner_id=owner_id).status,
            ApprovalStatus.REJECTED,
        )

    def test_modified_checkpoint_arguments_cannot_be_approved(self):
        task_id, owner_id, approval, waiting = self.create_waiting_approval()
        checkpoint = self.app.state.checkpoints.load(task_id, owner_id=owner_id)
        altered = (
            checkpoint.messages[0],
            ModelMessage(
                MessageRole.ASSISTANT,
                (),
                tool_calls=(ToolCall("call-approve", "publish", {"content": "changed"}),),
            ),
        )
        self.app.state.checkpoints.save(
            task_id,
            owner_id=owner_id,
            model="test-model",
            messages=altered,
            expected_version=checkpoint.version,
            pending_tool_call_id="call-approve",
        )
        approved = self.client.post(
            f"/v1/tasks/{task_id}/approvals/{approval.approval_id}/approve",
            headers=self.headers,
            json={"expected_version": waiting.version},
        )
        self.assertEqual(approved.status_code, 409, approved.text)

    def test_cancelling_task_revokes_pending_approvals(self):
        task_id, owner_id, approval, waiting = self.create_waiting_approval()
        cancelled = self.client.post(
            f"/v1/tasks/{task_id}/cancel",
            headers=self.headers,
            json={"expected_version": waiting.version},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        self.assertEqual(
            self.app.state.approvals.get(approval.approval_id, owner_id=owner_id).status,
            ApprovalStatus.REJECTED,
        )

    def test_task_events_endpoint_is_paginated_and_owner_scoped(self):
        created = self.client.post(
            "/v1/tasks", headers=self.headers, json={"title": "Track events"}
        )
        task_id = created.json()["task_id"]
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.PLANNING, owner_id=self.owner_id, expected_version=0
        )
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.RUNNING, owner_id=self.owner_id, expected_version=1
        )
        self.app.state.tasks.transition(
            task_id, TaskStatus.SUCCEEDED, owner_id=self.owner_id, expected_version=2
        )
        page = self.client.get(
            f"/v1/tasks/{task_id}/events?limit=2&after_index=1",
            headers=self.headers,
        )
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(
            [item["to_status"] for item in page.json()["items"]],
            ["planning", "running"],
        )
        self.assertTrue(page.json()["has_more"], page.json())
        self.assertEqual(page.json()["after_index"], 1)
        self.assertEqual(page.json()["next_index"], 3)
        final_page = self.client.get(
            f"/v1/tasks/{task_id}/events?after_index=3&limit=2",
            headers=self.headers,
        )
        self.assertEqual(
            [item["to_status"] for item in final_page.json()["items"]],
            ["succeeded"],
        )
        self.assertFalse(final_page.json()["has_more"])

    def test_task_event_stream_emits_history_and_terminal_event(self):
        created = self.client.post(
            "/v1/tasks", headers=self.headers, json={"title": "Stream events"}
        )
        task_id = created.json()["task_id"]
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.PLANNING, owner_id=self.owner_id, expected_version=0
        )
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.RUNNING, owner_id=self.owner_id, expected_version=1
        )
        self.app.state.tasks.transition(
            task_id, TaskStatus.SUCCEEDED, owner_id=self.owner_id, expected_version=2
        )
        with self.client.stream(
            "GET",
            f"/v1/tasks/{task_id}/events/stream?after_index=1",
            headers=self.headers,
        ) as response:
            self.assertEqual(response.status_code, 200)
            self.assertIn("text/event-stream", response.headers["content-type"])
            body = response.read().decode("utf-8")
        self.assertIn("event: task_event", body)
        self.assertIn("event: done", body)
        self.assertIn('"status"', body)
        self.assertIn("succeeded", body)

    def test_resume_endpoint_requeues_paused_task(self):
        created = self.client.post(
            "/v1/tasks", headers=self.headers, json={"title": "Resume me"}
        )
        task_id = created.json()["task_id"]
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.PLANNING, owner_id=self.owner_id, expected_version=0
        )
        task = self.app.state.tasks.transition(
            task_id, TaskStatus.RUNNING, owner_id=self.owner_id, expected_version=1
        )
        paused = self.app.state.tasks.transition(
            task_id, TaskStatus.PAUSED, owner_id=self.owner_id, expected_version=2
        )
        resumed = self.client.post(
            f"/v1/tasks/{task_id}/resume",
            headers=self.headers,
            json={"expected_version": paused.version},
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["status"], "queued")

    def test_resume_endpoint_cannot_bypass_pending_approval(self):
        task_id, _, _, waiting = self.create_waiting_approval()
        resumed = self.client.post(
            f"/v1/tasks/{task_id}/resume",
            headers=self.headers,
            json={"expected_version": waiting.version},
        )
        self.assertEqual(resumed.status_code, 409, resumed.text)

    def test_task_event_history_and_sse_stream_are_owner_scoped(self):
        created = self.client.post(
            "/v1/tasks", headers=self.headers, json={"title": "Observe events"}
        )
        task_id = created.json()["task_id"]
        cancelled = self.client.post(
            f"/v1/tasks/{task_id}/cancel",
            headers=self.headers,
            json={"expected_version": 0},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)

        history = self.client.get(
            f"/v1/tasks/{task_id}/events", headers=self.headers
        )
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(
            [item["to_status"] for item in history.json()["items"]],
            ["queued", "cancelled"],
        )
        later = self.client.get(
            f"/v1/tasks/{task_id}/events?after_index=1", headers=self.headers
        )
        self.assertEqual(len(later.json()["items"]), 1)
        self.assertEqual(later.json()["items"][0]["to_status"], "cancelled")

        stream = self.client.get(
            f"/v1/tasks/{task_id}/events/stream", headers=self.headers
        )
        self.assertEqual(stream.status_code, 200)
        self.assertIn("event: task_event", stream.text)
        self.assertIn("event: done", stream.text)

        missing = self.client.get(
            "/v1/tasks/not-a-task/events", headers=self.headers
        )
        self.assertEqual(missing.status_code, 404)

    def test_approval_review_requires_checkpoint_encryption_key(self):
        other_db = Path(self.temp_dir.name) / "no-key.sqlite3"
        app = create_app(database_path=other_db, bootstrap_token=self.bootstrap_token)
        client = TestClient(app)
        try:
            bootstrap = client.post(
                "/v1/auth/bootstrap",
                headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
                json={"email": "other@example.com", "password": "other strong password"},
            )
            self.assertEqual(bootstrap.status_code, 201)
            login = client.post(
                "/v1/auth/login",
                json={"email": "other@example.com", "password": "other strong password"},
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            task_response = client.post("/v1/tasks", headers=headers, json={"title": "Task"})
            task_id = task_response.json()["task_id"]
            owner_id = login.json()["user"]["user_id"]
            task = app.state.tasks.transition(
                task_id, TaskStatus.PLANNING, owner_id=owner_id, expected_version=0
            )
            app.state.tasks.transition(
                task_id, TaskStatus.RUNNING, owner_id=owner_id, expected_version=1
            )
            app.state.approvals.request(
                task_id, owner_id=owner_id, tool_name="publish",
                call_id="no-key-call", arguments={"content": "private"},
            )
            response = client.get(
                f"/v1/tasks/{task_id}/approvals", headers=headers
            )
            self.assertEqual(response.status_code, 503)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()

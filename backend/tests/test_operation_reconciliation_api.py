import hashlib
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.models.contracts import MessageRole, ModelMessage, ToolCall
from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key
from backend.app.tasks.state import TaskStatus


class OperationReconciliationApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "operations.sqlite3"
        self.bootstrap_token = "b" * 48
        self.checkpoint_key = generate_checkpoint_key()
        self.app = create_app(
            database_path=self.db_path,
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
        self.token = login.json()["access_token"]
        self.owner_id = login.json()["user"]["user_id"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        self.client.close()
        self.temp_dir.cleanup()

    def create_uncertain_operation(self, *, call_id="call-1", arguments=None):
        arguments = arguments or {"destination": "public-demo"}
        task = self.app.state.tasks.create(
            "Publish public demonstration", owner_id=self.owner_id,
            data_class="public",
        )
        for target in (
            TaskStatus.PLANNING,
            TaskStatus.RUNNING,
            TaskStatus.WAITING_FOR_RESOURCE,
        ):
            task = self.app.state.tasks.transition(
                task.task_id,
                target,
                owner_id=self.owner_id,
                expected_version=task.version,
            )
        idempotency_key = "aether:" + hashlib.sha256(
            f"{task.task_id}:{call_id}".encode("utf-8")
        ).hexdigest()
        operations = self.app.state.operations
        operations.begin(
            idempotency_key,
            task_id=task.task_id,
            owner_id=self.owner_id,
            tool_name="publish",
            call_id=call_id,
            arguments=arguments,
        )
        operations.mark_uncertain(idempotency_key, owner_id=self.owner_id)
        message = ModelMessage(
            MessageRole.ASSISTANT,
            (),
            tool_calls=(ToolCall(call_id, "publish", arguments),),
        )
        self.app.state.checkpoints.save(
            task.task_id,
            owner_id=self.owner_id,
            model="test-model",
            messages=(message,),
            pending_tool_call_id=call_id,
        )
        return task, idempotency_key

    def test_owner_can_inspect_and_reconcile_success_then_resume(self):
        task, key = self.create_uncertain_operation()
        listing = self.client.get(
            f"/v1/tasks/{task.task_id}/operations", headers=self.headers
        )
        self.assertEqual(listing.status_code, 200, listing.text)
        item = listing.json()["items"][0]
        self.assertEqual(item["idempotency_key"], key)
        self.assertEqual(item["tool_name"], "publish")
        self.assertEqual(item["arguments"], {"destination": "public-demo"})
        self.assertEqual(item["status"], "uncertain")

        reconciled = self.client.post(
            f"/v1/tasks/{task.task_id}/operations/{key}/reconcile-succeeded",
            headers=self.headers,
            json={
                "confirmed": True,
                "expected_version": task.version,
                "result": "External publication verified.",
            },
        )
        self.assertEqual(reconciled.status_code, 200, reconciled.text)
        self.assertEqual(reconciled.json()["operation"]["status"], "succeeded")

        refreshed = self.client.get(
            f"/v1/tasks/{task.task_id}/operations", headers=self.headers
        )
        self.assertEqual(refreshed.json()["items"][0]["result"], "External publication verified.")

        resumed = self.client.post(
            f"/v1/tasks/{task.task_id}/resume",
            headers=self.headers,
            json={"expected_version": task.version},
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["task"]["status"], "queued")

    def test_owner_can_confirm_not_executed_then_resume(self):
        task, key = self.create_uncertain_operation(call_id="call-2")
        response = self.client.post(
            f"/v1/tasks/{task.task_id}/operations/{key}/reconcile-not-executed",
            headers=self.headers,
            json={"confirmed": True, "expected_version": task.version},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["operation"]["status"], "retryable")

        resumed = self.client.post(
            f"/v1/tasks/{task.task_id}/resume",
            headers=self.headers,
            json={"expected_version": task.version},
        )
        self.assertEqual(resumed.status_code, 200, resumed.text)
        self.assertEqual(resumed.json()["task"]["status"], "queued")

    def test_reconciliation_rejects_stale_task_version(self):
        task, key = self.create_uncertain_operation(call_id="call-3")
        response = self.client.post(
            f"/v1/tasks/{task.task_id}/operations/{key}/reconcile-not-executed",
            headers=self.headers,
            json={"confirmed": True, "expected_version": task.version - 1},
        )
        self.assertEqual(response.status_code, 409)

    def test_reconciliation_rejects_checkpoint_argument_mismatch(self):
        task, key = self.create_uncertain_operation(call_id="call-4")
        checkpoint = self.app.state.checkpoints.load(
            task.task_id, owner_id=self.owner_id
        )
        changed = ModelMessage(
            MessageRole.ASSISTANT,
            (),
            tool_calls=(ToolCall("call-4", "publish", {"destination": "different"}),),
        )
        self.app.state.checkpoints.save(
            task.task_id,
            owner_id=self.owner_id,
            model="test-model",
            messages=(changed,),
            expected_version=checkpoint.version,
            pending_tool_call_id="call-4",
        )
        response = self.client.get(
            f"/v1/tasks/{task.task_id}/operations", headers=self.headers
        )
        self.assertEqual(response.status_code, 409)

    def test_operation_endpoints_require_encrypted_checkpoint_key(self):
        app = create_app(
            database_path=Path(self.temp_dir.name) / "no-key.sqlite3",
            bootstrap_token=self.bootstrap_token,
        )
        client = TestClient(app)
        try:
            bootstrap = client.post(
                "/v1/auth/bootstrap",
                headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
                json={"email": "second@example.com", "password": "another strong password"},
            )
            self.assertEqual(bootstrap.status_code, 201)
            login = client.post(
                "/v1/auth/login",
                json={"email": "second@example.com", "password": "another strong password"},
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            created = client.post(
                "/v1/tasks", headers=headers, json={"title": "Test operation visibility"}
            )
            self.assertEqual(created.status_code, 201, created.text)
            response = client.get(
                f"/v1/tasks/{created.json()['task_id']}/operations",
                headers=headers,
            )
            self.assertEqual(response.status_code, 503)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()

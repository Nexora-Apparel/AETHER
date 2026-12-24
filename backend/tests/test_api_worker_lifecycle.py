import asyncio
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.persistence.sqlite_checkpoints import CheckpointIntegrityError, decode_checkpoint_key, generate_checkpoint_key
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.factory import build_mock_worker
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import TaskWorker, WorkerConfig


class ApiWorkerLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "worker-api.sqlite3"
        self.bootstrap_token = "c" * 48

    def create_owner(self, client):
        boot = client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(boot.status_code, 201, boot.text)
        login = client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        return {"Authorization": f"Bearer {login.json()['access_token']}"}

    def test_api_lifespan_starts_worker_and_processes_new_task(self):
        processed = threading.Event()

        async def handler(context):
            self.assertEqual(context.owner_id, self.owner_id)
            processed.set()
            return TaskStatus.SUCCEEDED

        repository = SQLiteTaskRepository(self.database)
        worker = TaskWorker(
            repository,
            handler,
            WorkerConfig(
                "api-worker",
                lease_ttl=timedelta(seconds=2),
                heartbeat_interval=0.1,
            ),
        )
        app = create_app(
            database_path=self.database,
            bootstrap_token=self.bootstrap_token,
            worker=worker,
        )
        with TestClient(app) as client:
            headers = self.create_owner(client)
            self.owner_id = app.state.users.get_by_id(
                app.state.sessions.verify(headers["Authorization"][7:]).owner_id
            ).user_id
            created = client.post(
                "/v1/tasks", headers=headers, json={"title": "Run this task"}
            )
            self.assertEqual(created.status_code, 201, created.text)
            task_id = created.json()["task_id"]
            self.assertTrue(processed.wait(timeout=3))
            loaded = None
            for _ in range(40):
                loaded = client.get(f"/v1/tasks/{task_id}", headers=headers)
                if loaded.json()["status"] == "succeeded":
                    break
                time.sleep(0.05)
            self.assertEqual(loaded.json()["status"], "succeeded")

    def test_mock_agent_result_is_available_through_authenticated_api(self):
        encoded_key = generate_checkpoint_key()
        worker = build_mock_worker(
            self.database,
            decode_checkpoint_key(encoded_key),
            worker_id="api-mock-worker",
            mock_response="Completed locally without external inference.",
        )
        app = create_app(
            database_path=self.database,
            bootstrap_token=self.bootstrap_token,
            checkpoint_key=encoded_key,
            worker=worker,
        )
        with TestClient(app) as client:
            headers = self.create_owner(client)
            created = client.post(
                "/v1/tasks", headers=headers, json={"title": "Return a local result"}
            )
            self.assertEqual(created.status_code, 201, created.text)
            task_id = created.json()["task_id"]
            result = None
            for _ in range(60):
                result = client.get(
                    f"/v1/tasks/{task_id}/result", headers=headers
                )
                if result.status_code == 200:
                    break
                time.sleep(0.05)
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(
                result.json()["result"],
                "Completed locally without external inference.",
            )
            self.assertEqual(result.json()["status"], "succeeded")

            original_load = app.state.checkpoints.load
            def corrupted_load(*args, **kwargs):
                raise CheckpointIntegrityError("internal integrity detail")
            app.state.checkpoints.load = corrupted_load
            corrupted = client.get(
                f"/v1/tasks/{task_id}/result", headers=headers
            )
            self.assertEqual(corrupted.status_code, 409)
            self.assertEqual(
                corrupted.json()["detail"],
                "Encrypted task state failed integrity or schema validation",
            )
            app.state.checkpoints.load = original_load

    def test_api_shutdown_cancels_active_worker_and_pauses_task(self):
        started = threading.Event()
        cancelled = threading.Event()

        async def handler(_):
            started.set()
            try:
                await asyncio.sleep(60)
                return TaskStatus.SUCCEEDED
            except asyncio.CancelledError:
                cancelled.set()
                raise

        repository = SQLiteTaskRepository(self.database)
        worker = TaskWorker(
            repository,
            handler,
            WorkerConfig(
                "shutdown-worker",
                lease_ttl=timedelta(seconds=2),
                heartbeat_interval=0.1,
            ),
        )
        app = create_app(
            database_path=self.database,
            bootstrap_token=self.bootstrap_token,
            worker=worker,
        )
        with TestClient(app) as client:
            headers = self.create_owner(client)
            created = client.post(
                "/v1/tasks", headers=headers, json={"title": "Stop me cleanly"}
            )
            task_id = created.json()["task_id"]
            self.assertTrue(started.wait(timeout=3))

        self.assertTrue(cancelled.wait(timeout=1))
        owner = app.state.users.authenticate(
            "owner@example.com", "owner strong password"
        )
        saved = app.state.tasks.get(task_id, owner_id=owner.user_id)
        self.assertEqual(saved.status, TaskStatus.PAUSED)


if __name__ == "__main__":
    unittest.main()

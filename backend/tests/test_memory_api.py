import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key


class MemoryApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "memory-api.sqlite3"
        self.bootstrap_token = "b" * 48
        self.app = create_app(
            database_path=self.database,
            bootstrap_token=self.bootstrap_token,
            checkpoint_key=generate_checkpoint_key(),
        )
        self.client = TestClient(self.app)
        bootstrap = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "memory-owner@example.com", "password": "strong owner password"},
        )
        self.assertEqual(bootstrap.status_code, 201, bootstrap.text)
        login = self.client.post(
            "/v1/auth/login",
            json={"email": "memory-owner@example.com", "password": "strong owner password"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        self.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def tearDown(self):
        self.client.close()

    def payload(self):
        return {
            "kind": "semantic",
            "sensitivity": "public",
            "title": "Response preference",
            "content": "Use concise technical explanations.",
            "source": "user-approved",
            "provenance": "User entered this memory explicitly.",
            "share_with_model": True,
        }

    def test_memory_crud_and_optimistic_versioning(self):
        created = self.client.post(
            "/v1/memory", headers=self.headers, json=self.payload()
        )
        self.assertEqual(created.status_code, 201, created.text)
        record = created.json()["memory"]
        memory_id = record["memory_id"]
        self.assertEqual(record["version"], 0)

        listed = self.client.get("/v1/memory", headers=self.headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()["items"]), 1)

        updated_payload = {
            "sensitivity": "public",
            "title": "Updated preference",
            "content": "Use precise technical language.",
            "source": "user-approved",
            "provenance": "User entered this memory explicitly.",
            "share_with_model": True,
            "retention_days": None,
            "expected_version": 0,
        }
        updated = self.client.put(
            f"/v1/memory/{memory_id}",
            headers=self.headers,
            json=updated_payload,
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["memory"]["version"], 1)

        stale = self.client.put(
            f"/v1/memory/{memory_id}",
            headers=self.headers,
            json=updated_payload,
        )
        self.assertEqual(stale.status_code, 409)

        deleted = self.client.delete(
            f"/v1/memory/{memory_id}?expected_version=1",
            headers=self.headers,
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(deleted.json()["deleted"])

    def test_long_task_instruction_is_encrypted_before_task_is_queued(self):
        response = self.client.post(
            "/v1/tasks",
            headers=self.headers,
            json={
                "title": "Public research report",
                "instruction": "Compare three sources and cite every factual claim.",
                "data_class": "public",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        task = response.json()
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["version"], 1)
        self.assertEqual(
            self.app.state.task_inputs.get(task["task_id"], owner_id=self._owner_id()),
            "Compare three sources and cite every factual claim.",
        )
        with sqlite3.connect(self.database) as connection:
            ciphertext = connection.execute(
                "SELECT instruction_ciphertext FROM task_inputs WHERE task_id = ?",
                (task["task_id"],),
            ).fetchone()[0]
        self.assertNotIn(b"Compare three sources", ciphertext)

    def _owner_id(self):
        return self.app.state.users.get_by_email("memory-owner@example.com").user_id

    def test_memory_endpoints_require_authentication(self):
        response = self.client.get("/v1/memory")
        self.assertEqual(response.status_code, 401)

    def test_memory_is_not_available_without_encryption_key(self):
        app = create_app(
            database_path=self.database.parent / "no-key.sqlite3",
            bootstrap_token=self.bootstrap_token,
        )
        client = TestClient(app)
        try:
            bootstrap = client.post(
                "/v1/auth/bootstrap",
                headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
                json={"email": "no-key@example.com", "password": "strong owner password"},
            )
            self.assertEqual(bootstrap.status_code, 201, bootstrap.text)
            login = client.post(
                "/v1/auth/login",
                json={"email": "no-key@example.com", "password": "strong owner password"},
            )
            headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
            response = client.get("/v1/memory", headers=headers)
            self.assertEqual(response.status_code, 503)
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()

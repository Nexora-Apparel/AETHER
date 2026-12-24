import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.api.app import create_app


class AetherApiTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "api.sqlite3"
        self.bootstrap_token = "a" * 48
        self.app = create_app(
            database_path=self.db_path,
            bootstrap_token=self.bootstrap_token,
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp_dir.cleanup()

    def bootstrap_and_login(self):
        response = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(len(response.json()["recovery_codes"]), 10)
        login = self.client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(login.status_code, 200, login.text)
        return login.json()["access_token"]

    def test_health_and_security_headers(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.json(), {"status": "ok"})
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    def test_bootstrap_requires_secret_and_is_one_time(self):
        bad = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": "wrong"},
            json={"email": "owner@example.com", "password": "owner strong password"},
        )
        self.assertEqual(bad.status_code, 403)
        token = self.bootstrap_and_login()
        self.assertTrue(token)
        second = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "other@example.com", "password": "another strong password"},
        )
        self.assertEqual(second.status_code, 409)

    def test_long_task_instruction_requires_encryption_key(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        response = self.client.post(
            "/v1/tasks",
            headers=headers,
            json={
                "title": "Research summary",
                "instruction": "Compare several sources and provide citations.",
            },
        )
        self.assertEqual(response.status_code, 503)
        tasks = self.client.get("/v1/tasks", headers=headers)
        self.assertEqual(tasks.json()["items"], [])

    def test_task_submission_is_rate_limited_without_unbounded_queue_growth(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        for index in range(5):
            created = self.client.post(
                "/v1/tasks",
                headers=headers,
                json={"title": f"Task {index + 1}"},
            )
            self.assertEqual(created.status_code, 201, created.text)
        limited = self.client.post(
            "/v1/tasks",
            headers=headers,
            json={"title": "Task beyond per-minute limit"},
        )
        self.assertEqual(limited.status_code, 429, limited.text)
        self.assertEqual(limited.headers["retry-after"], "60")
        self.assertEqual(
            limited.json()["detail"],
            "Task queue capacity or submission rate limit reached",
        )

    def test_task_data_classification_defaults_confidential_and_accepts_public_opt_in(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        private_task = self.client.post(
            "/v1/tasks",
            headers=headers,
            json={"title": "Personal task"},
        )
        self.assertEqual(private_task.status_code, 201, private_task.text)
        self.assertEqual(private_task.json()["data_class"], "confidential")

        public_task = self.client.post(
            "/v1/tasks",
            headers=headers,
            json={"title": "Research public documentation", "data_class": "public"},
        )
        self.assertEqual(public_task.status_code, 201, public_task.text)
        self.assertEqual(public_task.json()["data_class"], "public")

        invalid_task = self.client.post(
            "/v1/tasks",
            headers=headers,
            json={"title": "Invalid classification", "data_class": "unknown"},
        )
        self.assertEqual(invalid_task.status_code, 422)

    def test_task_endpoints_require_authentication_and_are_owner_scoped(self):
        unauthorized = self.client.post("/v1/tasks", json={"title": "No auth"})
        self.assertEqual(unauthorized.status_code, 401, unauthorized.text)
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        created = self.client.post(
            "/v1/tasks", headers=headers, json={"title": "Prepare a plan"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        task = created.json()
        loaded = self.client.get(f"/v1/tasks/{task['task_id']}", headers=headers)
        self.assertEqual(loaded.status_code, 200)
        self.assertEqual(loaded.json()["title"], "Prepare a plan")
        cancelled = self.client.post(
            f"/v1/tasks/{task['task_id']}/cancel",
            headers=headers,
            json={"expected_version": 0},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        conflict = self.client.post(
            f"/v1/tasks/{task['task_id']}/cancel",
            headers=headers,
            json={"expected_version": 0},
        )
        self.assertEqual(conflict.status_code, 409)

    def test_task_listing_is_authenticated_and_paginated(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        self.client.post("/v1/tasks", headers=headers, json={"title": "First"})
        self.client.post("/v1/tasks", headers=headers, json={"title": "Second"})
        unauthenticated = self.client.get("/v1/tasks")
        self.assertEqual(unauthenticated.status_code, 401, unauthenticated.text)
        page = self.client.get("/v1/tasks?limit=1&offset=0", headers=headers)
        self.assertEqual(page.status_code, 200, page.text)
        self.assertEqual(len(page.json()["items"]), 1)
        self.assertTrue(page.json()["has_more"])
        final_page = self.client.get("/v1/tasks?limit=1&offset=1", headers=headers)
        self.assertEqual(final_page.status_code, 200)
        self.assertFalse(final_page.json()["has_more"])
        invalid = self.client.get("/v1/tasks?limit=101", headers=headers)
        self.assertEqual(invalid.status_code, 422)

    def test_refresh_rotates_token_and_rejects_reuse(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        refreshed = self.client.post("/v1/auth/refresh", headers=headers)
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        new_token = refreshed.json()["access_token"]
        self.assertNotEqual(token, new_token)
        old_token_reuse = self.client.post("/v1/auth/refresh", headers=headers)
        self.assertEqual(old_token_reuse.status_code, 401)
        new_headers = {"Authorization": f"Bearer {new_token}"}
        task = self.client.post(
            "/v1/tasks", headers=new_headers, json={"title": "Fresh session"},
        )
        self.assertEqual(task.status_code, 201, task.text)

    def test_logout_revokes_bearer_token(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        response = self.client.post("/v1/auth/logout", headers=headers)
        self.assertEqual(response.status_code, 204, response.text)
        again = self.client.post("/v1/tasks", headers=headers, json={"title": "Blocked"})
        self.assertEqual(again.status_code, 401)

    def test_recovery_code_resets_password_and_invalidates_old_session(self):
        token = self.bootstrap_and_login()
        headers = {"Authorization": f"Bearer {token}"}
        codes_response = self.client.post("/v1/auth/recovery-codes", headers=headers)
        self.assertEqual(codes_response.status_code, 200, codes_response.text)
        code = codes_response.json()["recovery_codes"][0]
        recovered = self.client.post(
            "/v1/auth/recover",
            json={
                "email": "owner@example.com",
                "recovery_code": code,
                "new_password": "new owner password",
            },
        )
        self.assertEqual(recovered.status_code, 200, recovered.text)
        blocked = self.client.post("/v1/tasks", headers=headers, json={"title": "Old token"})
        self.assertEqual(blocked.status_code, 401)
        new_login = self.client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "new owner password"},
        )
        self.assertEqual(new_login.status_code, 200)

    def test_bootstrap_rejects_short_password_without_echoing_it(self):
        short_password = "tiny"
        response = self.client.post(
            "/v1/auth/bootstrap",
            headers={"X-Aether-Bootstrap-Token": self.bootstrap_token},
            json={"email": "owner@example.com", "password": short_password},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(short_password, response.text)
        self.assertEqual(self.app.state.users.count_users(), 0)

    def test_validation_response_does_not_echo_submitted_password(self):
        response = self.client.post(
            "/v1/auth/login",
            json={"email": "x", "password": "do-not-echo-this"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("do-not-echo-this", response.text)


if __name__ == "__main__":
    unittest.main()

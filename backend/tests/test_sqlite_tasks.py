import os
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository, TaskCapacityExceeded, TaskLeaseError
from backend.app.tasks.state import TaskStatus, TaskVersionConflict


class SQLiteTaskRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "aether.sqlite3"
        self.repo = SQLiteTaskRepository(self.db_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_task_and_event_history_survive_repository_restart(self):
        task = self.repo.create("Persist me", owner_id="user-1")
        task = self.repo.transition(
            task.task_id, TaskStatus.PLANNING,
            owner_id="user-1", expected_version=0,
        )
        reopened = SQLiteTaskRepository(self.db_path)
        loaded = reopened.get(task.task_id, owner_id="user-1")
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.status, TaskStatus.PLANNING)
        self.assertEqual(loaded.version, 1)
        self.assertEqual(len(loaded.events), 2)

    def test_task_data_classification_persists_across_restart(self):
        task = self.repo.create(
            "Public research", owner_id="user-1", data_class="public"
        )
        reopened = SQLiteTaskRepository(self.db_path)
        loaded = reopened.get(task.task_id, owner_id="user-1")
        self.assertEqual(loaded.data_class, "public")

    def test_existing_database_migrates_tasks_to_confidential_by_default(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.execute("""
                CREATE TABLE tasks (
                    task_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE task_events (
                    event_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    reason TEXT
                )
            """)
            connection.execute("""
                CREATE TABLE task_leases (
                    task_id TEXT PRIMARY KEY,
                    worker_id TEXT NOT NULL,
                    token_digest TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
            """)
        migrated = SQLiteTaskRepository(legacy_path)
        task = migrated.create("Legacy-safe default", owner_id="user-1")
        self.assertEqual(task.data_class, "confidential")
        with sqlite3.connect(legacy_path) as connection:
            column_names = {
                row[1] for row in connection.execute("PRAGMA table_info(tasks)")
            }
        self.assertIn("data_class", column_names)

    def test_invalid_task_data_classification_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "data_class"):
            self.repo.create(
                "Unsafe classification", owner_id="user-1", data_class="secret"
            )

    def test_owner_scope_prevents_cross_user_reads_and_writes(self):
        task = self.repo.create("Private task", owner_id="owner-a")
        self.assertIsNone(self.repo.get(task.task_id, owner_id="owner-b"))
        self.assertIsNone(self.repo.transition(
            task.task_id, TaskStatus.CANCELLED,
            owner_id="owner-b", expected_version=0,
        ))

    def test_owner_task_listing_is_paginated_and_private(self):
        first = self.repo.create("Owner one task A", owner_id="owner-1")
        self.repo.create("Owner two private task", owner_id="owner-2")
        self.repo.create("Owner one task B", owner_id="owner-1")
        page = self.repo.list_for_owner(owner_id="owner-1", limit=1, offset=0)
        self.assertEqual(len(page), 1)
        self.assertEqual(page[0].title, "Owner one task B")
        second_page = self.repo.list_for_owner(owner_id="owner-1", limit=1, offset=1)
        self.assertEqual(len(second_page), 1)
        self.assertEqual(second_page[0].title, "Owner one task A")
        self.assertEqual(len(self.repo.list_for_owner(owner_id="owner-1")), 2)
        self.assertEqual(self.repo.list_for_owner(owner_id="owner-2")[0].title, "Owner two private task")

    def test_active_task_capacity_is_atomic_and_owner_scoped(self):
        self.repo.create_with_limits(
            "owner one active 1", owner_id="owner-1",
            max_active_tasks=2, max_created_per_minute=100,
        )
        self.repo.create_with_limits(
            "owner one active 2", owner_id="owner-1",
            max_active_tasks=2, max_created_per_minute=100,
        )
        with self.assertRaises(TaskCapacityExceeded):
            self.repo.create_with_limits(
                "owner one active 3", owner_id="owner-1",
                max_active_tasks=2, max_created_per_minute=100,
            )
        other_owner = self.repo.create_with_limits(
            "owner two active 1", owner_id="owner-2",
            max_active_tasks=2, max_created_per_minute=100,
        )
        self.assertEqual(other_owner.title, "owner two active 1")

    def test_task_listing_rejects_invalid_pagination(self):
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", limit=0)
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", limit=102)
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", offset=-1)

    def test_claim_is_atomic_and_worker_lease_blocks_other_workers(self):
        self.repo.create("Queued task", owner_id="user-1")
        now = datetime.now(timezone.utc)
        claim = self.repo.claim_next(
            "worker-a", lease_ttl=timedelta(minutes=1), now=now,
        )
        self.assertIsNotNone(claim)
        self.assertEqual(claim.task.status, TaskStatus.PLANNING)
        self.assertEqual(claim.task.version, 1)
        self.assertIsNone(self.repo.claim_next("worker-b", now=now))
        self.assertIsNone(self.repo.heartbeat(
            claim.task.task_id, "worker-a", "wrong-token", now=now,
        ))
        renewed = self.repo.heartbeat(
            claim.task.task_id, "worker-a", claim.token,
            lease_ttl=timedelta(minutes=2), now=now,
        )
        self.assertEqual(renewed, now + timedelta(minutes=2))

    def test_expired_lease_can_be_reclaimed_and_old_token_is_invalid(self):
        self.repo.create("Recoverable task", owner_id="user-1")
        now = datetime.now(timezone.utc)
        first = self.repo.claim_next(
            "worker-a", lease_ttl=timedelta(seconds=30), now=now,
        )
        second = self.repo.claim_next(
            "worker-b", lease_ttl=timedelta(minutes=1),
            now=now + timedelta(seconds=31),
        )
        self.assertIsNotNone(second)
        self.assertEqual(second.task.task_id, first.task.task_id)
        self.assertIsNone(self.repo.heartbeat(
            first.task.task_id, "worker-a", first.token,
            now=now + timedelta(seconds=32),
        ))
        running = self.repo.transition_claimed(
            second.task.task_id,
            TaskStatus.RUNNING,
            owner_id="user-1",
            worker_id="worker-b",
            token=second.token,
            expected_version=second.task.version,
            now=now + timedelta(seconds=32),
        )
        self.assertEqual(running.status, TaskStatus.RUNNING)

    def test_expired_running_lease_recovers_through_paused_to_planning(self):
        task = self.repo.create("Interrupted task", owner_id="user-1")
        now = datetime.now(timezone.utc)
        first = self.repo.claim_next(
            "worker-a", lease_ttl=timedelta(seconds=30), now=now,
        )
        running = self.repo.transition_claimed(
            task.task_id,
            TaskStatus.RUNNING,
            owner_id="user-1",
            worker_id="worker-a",
            token=first.token,
            expected_version=first.task.version,
            now=now,
        )
        second = self.repo.claim_next(
            "worker-b",
            lease_ttl=timedelta(minutes=1),
            now=now + timedelta(seconds=31),
        )
        self.assertEqual(second.task.status, TaskStatus.PLANNING)
        self.assertEqual(second.task.version, running.version + 2)
        self.assertEqual(second.task.events[-2].to_status, TaskStatus.PAUSED)
        self.assertEqual(second.task.events[-1].to_status, TaskStatus.PLANNING)

    def test_worker_can_complete_task_and_terminal_transition_releases_lease(self):
        self.repo.create("Complete task", owner_id="user-1")
        now = datetime.now(timezone.utc)
        claim = self.repo.claim_next("worker-a", now=now)
        running = self.repo.transition_claimed(
            claim.task.task_id,
            TaskStatus.RUNNING,
            owner_id="user-1",
            worker_id="worker-a",
            token=claim.token,
            expected_version=claim.task.version,
            now=now,
        )
        succeeded = self.repo.transition_claimed(
            claim.task.task_id,
            TaskStatus.SUCCEEDED,
            owner_id="user-1",
            worker_id="worker-a",
            token=claim.token,
            expected_version=running.version,
            now=now,
        )
        self.assertEqual(succeeded.status, TaskStatus.SUCCEEDED)
        self.assertFalse(self.repo.release_claim(
            claim.task.task_id, "worker-a", claim.token,
        ))
        self.assertIsNone(self.repo.claim_next("worker-b", now=now))

    def test_user_cancellation_invalidates_active_worker_lease(self):
        task = self.repo.create("Cancel running task", owner_id="user-1")
        now = datetime.now(timezone.utc)
        claim = self.repo.claim_next("worker-a", now=now)
        self.repo.transition(
            task.task_id,
            TaskStatus.CANCELLED,
            owner_id="user-1",
            expected_version=claim.task.version,
            reason="cancelled by owner",
        )
        with self.assertRaises(TaskLeaseError):
            self.repo.transition_claimed(
                task.task_id,
                TaskStatus.RUNNING,
                owner_id="user-1",
                worker_id="worker-a",
                token=claim.token,
                expected_version=claim.task.version,
                now=now,
            )

    def test_empty_worker_and_nonpositive_lease_are_rejected(self):
        with self.assertRaises(ValueError):
            self.repo.claim_next(" ")
        with self.assertRaises(ValueError):
            self.repo.claim_next("worker", lease_ttl=timedelta(seconds=0))

    def test_stale_version_is_rejected(self):
        task = self.repo.create("Concurrent", owner_id="user-1")
        self.repo.transition(
            task.task_id, TaskStatus.PLANNING,
            owner_id="user-1", expected_version=0,
        )
        with self.assertRaises(TaskVersionConflict):
            self.repo.transition(
                task.task_id, TaskStatus.CANCELLED,
                owner_id="user-1", expected_version=0,
            )

    @unittest.skipUnless(os.name == "posix", "POSIX file permissions required")
    def test_database_file_is_private_to_current_user(self):
        mode = stat.S_IMODE(self.db_path.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_memory_database_is_rejected_for_multi_connection_repository(self):
        with self.assertRaises(ValueError):
            SQLiteTaskRepository(":memory:")

    def test_empty_owner_is_rejected(self):
        with self.assertRaises(ValueError):
            self.repo.create("No owner", owner_id=" ")


if __name__ == "__main__":
    unittest.main()

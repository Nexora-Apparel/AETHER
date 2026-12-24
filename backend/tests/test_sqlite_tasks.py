import os
import stat
import tempfile
import unittest
from pathlib import Path

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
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

    def test_task_listing_rejects_invalid_pagination(self):
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", limit=0)
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", limit=101)
        with self.assertRaises(ValueError):
            self.repo.list_for_owner(owner_id="user-1", offset=-1)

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

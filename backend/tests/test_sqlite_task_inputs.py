import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.app.persistence.sqlite_task_inputs import (
    SQLiteTaskInputRepository,
    TaskInputConflict,
    TaskInputError,
    TaskInputIntegrityError,
)
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import TaskStatus


class SQLiteTaskInputRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "task-inputs.sqlite3"
        self.key = bytes(range(32))
        self.tasks = SQLiteTaskRepository(self.database)
        self.repository = SQLiteTaskInputRepository(self.database, self.key)
        self.task = self.tasks.create(
            "Research task",
            owner_id="owner-1",
            initial_status=TaskStatus.PAUSED,
        )

    def test_instruction_is_encrypted_owner_scoped_and_persistent(self):
        instruction = "Compare three public sources and cite every factual claim."
        self.repository.save(
            self.task.task_id, instruction, owner_id="owner-1"
        )
        with sqlite3.connect(self.database) as connection:
            ciphertext = connection.execute(
                "SELECT instruction_ciphertext FROM task_inputs WHERE task_id = ?",
                (self.task.task_id,),
            ).fetchone()[0]
        self.assertNotIn(b"Compare three public sources", ciphertext)
        self.assertEqual(
            self.repository.get(self.task.task_id, owner_id="owner-1"),
            instruction,
        )
        self.assertIsNone(
            self.repository.get(self.task.task_id, owner_id="owner-2")
        )

    def test_instruction_can_be_saved_only_once(self):
        self.repository.save(
            self.task.task_id, "Initial instructions", owner_id="owner-1"
        )
        with self.assertRaises(TaskInputConflict):
            self.repository.save(
                self.task.task_id, "Replacement instructions", owner_id="owner-1"
            )

    def test_wrong_key_and_ciphertext_tampering_fail_closed(self):
        self.repository.save(
            self.task.task_id, "Confidential instruction", owner_id="owner-1"
        )
        wrong = SQLiteTaskInputRepository(self.database, b"x" * 32)
        with self.assertRaises(TaskInputIntegrityError):
            wrong.get(self.task.task_id, owner_id="owner-1")
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "UPDATE task_inputs SET instruction_ciphertext = ? WHERE task_id = ?",
                (b"tampered", self.task.task_id),
            )
        with self.assertRaises(TaskInputIntegrityError):
            self.repository.get(self.task.task_id, owner_id="owner-1")

    def test_rejects_empty_or_oversized_instructions(self):
        with self.assertRaises(ValueError):
            self.repository.save(self.task.task_id, "  ", owner_id="owner-1")
        with self.assertRaises(ValueError):
            self.repository.save(
                self.task.task_id, "x" * 16_385, owner_id="owner-1"
            )

    def test_missing_or_wrong_owner_task_cannot_receive_instruction(self):
        with self.assertRaisesRegex(TaskInputError, "not found for this owner"):
            self.repository.save(
                self.task.task_id, "Wrong owner", owner_id="owner-2"
            )


if __name__ == "__main__":
    unittest.main()

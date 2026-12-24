import base64
import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.app.persistence.sqlite_checkpoints import (
    CheckpointError,
    CheckpointIntegrityError,
    CheckpointVersionConflict,
    SQLiteCheckpointRepository,
    decode_checkpoint_key,
    generate_checkpoint_key,
)
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository


class SQLiteCheckpointRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "aether.sqlite3"
        self.tasks = SQLiteTaskRepository(self.database)
        self.task = self.tasks.create("private agent task", owner_id="owner-a")
        self.key = bytes(range(32))
        self.repository = SQLiteCheckpointRepository(self.database, self.key)

    def test_round_trip_survives_repository_restart(self):
        payload = {
            "model": "offline-mock",
            "messages": [
                {"role": "user", "content": "private note"},
                {"role": "assistant", "content": "working"},
            ],
            "pending": None,
        }
        saved = self.repository.save(
            self.task.task_id, owner_id="owner-a", payload=payload
        )
        reopened = SQLiteCheckpointRepository(self.database, self.key)
        loaded = reopened.load(self.task.task_id, owner_id="owner-a")
        self.assertEqual(saved.version, 1)
        self.assertEqual(loaded.payload, payload)

    def test_plaintext_is_not_stored_in_sqlite(self):
        secret_text = "highly-private-conversation-marker"
        self.repository.save(
            self.task.task_id,
            owner_id="owner-a",
            payload={"messages": [{"content": secret_text}]},
        )
        with sqlite3.connect(self.database) as connection:
            row = connection.execute(
                "SELECT ciphertext FROM agent_checkpoints WHERE task_id = ?",
                (self.task.task_id,),
            ).fetchone()
        self.assertNotIn(secret_text.encode(), row[0])

    def test_owner_scope_prevents_cross_user_reads_and_deletes(self):
        self.repository.save(
            self.task.task_id, owner_id="owner-a", payload={"answer": "secret"}
        )
        self.assertIsNone(
            self.repository.load(self.task.task_id, owner_id="owner-b")
        )
        self.assertFalse(
            self.repository.delete(self.task.task_id, owner_id="owner-b")
        )
        self.assertIsNotNone(
            self.repository.load(self.task.task_id, owner_id="owner-a")
        )

    def test_checkpoint_uses_optimistic_versioning(self):
        first = self.repository.save(
            self.task.task_id, owner_id="owner-a", payload={"step": 1}
        )
        second = self.repository.save(
            self.task.task_id,
            owner_id="owner-a",
            payload={"step": 2},
            expected_version=first.version,
        )
        self.assertEqual(second.version, 2)
        with self.assertRaises(CheckpointVersionConflict):
            self.repository.save(
                self.task.task_id,
                owner_id="owner-a",
                payload={"step": 3},
                expected_version=1,
            )

    def test_modified_ciphertext_fails_authentication(self):
        self.repository.save(
            self.task.task_id, owner_id="owner-a", payload={"answer": "secret"}
        )
        with sqlite3.connect(self.database) as connection:
            ciphertext = connection.execute(
                "SELECT ciphertext FROM agent_checkpoints WHERE task_id = ?",
                (self.task.task_id,),
            ).fetchone()[0]
            tampered = bytes([ciphertext[0] ^ 1]) + ciphertext[1:]
            connection.execute(
                "UPDATE agent_checkpoints SET ciphertext = ? WHERE task_id = ?",
                (tampered, self.task.task_id),
            )
        with self.assertRaises(CheckpointIntegrityError):
            self.repository.load(self.task.task_id, owner_id="owner-a")

    def test_wrong_key_fails_authentication(self):
        self.repository.save(
            self.task.task_id, owner_id="owner-a", payload={"answer": "secret"}
        )
        wrong = SQLiteCheckpointRepository(self.database, b"x" * 32)
        with self.assertRaises(CheckpointIntegrityError):
            wrong.load(self.task.task_id, owner_id="owner-a")

    def test_unknown_task_cannot_receive_checkpoint(self):
        with self.assertRaises(CheckpointError):
            self.repository.save(
                "not-a-task", owner_id="owner-a", payload={"answer": "secret"}
            )

    def test_key_generation_and_validation(self):
        encoded = generate_checkpoint_key()
        self.assertEqual(len(decode_checkpoint_key(encoded)), 32)
        self.assertEqual(decode_checkpoint_key(base64.urlsafe_b64encode(self.key).decode()), self.key)
        with self.assertRaises(ValueError):
            decode_checkpoint_key("not-a-valid-key")
        with self.assertRaises(ValueError):
            SQLiteCheckpointRepository(self.database, b"short")


if __name__ == "__main__":
    unittest.main()

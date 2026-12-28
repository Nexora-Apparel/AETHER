from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path


class CloudflareTaskResultMigrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript("""
            CREATE TABLE schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY,
                owner_id TEXT NOT NULL
            );
        """)
        migration = (
            Path(__file__).resolve().parents[1]
            / "cloudflare" / "migrations" / "0008_task_results.sql"
        )
        self.connection.executescript(migration.read_text(encoding="utf-8"))

    def tearDown(self):
        self.connection.close()

    def test_migration_creates_encrypted_result_table_and_version(self):
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(task_results)")
        }
        self.assertEqual(
            columns,
            {"task_id", "owner_id", "nonce", "result_ciphertext", "created_at"},
        )
        version = self.connection.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("0008_task_results",),
        ).fetchone()
        self.assertIsNotNone(version)
        budget_columns = {
            row[1] for row in self.connection.execute(
                "PRAGMA table_info(scheduled_task_budget)"
            )
        }
        self.assertEqual(budget_columns, {"budget_day", "tasks_started", "updated_at"})
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                """INSERT INTO scheduled_task_budget
                   (budget_day, tasks_started, updated_at) VALUES (?, ?, ?)""",
                ("2026-12-28", 6, "2026-12-28T00:00:00Z"),
            )

    def test_task_deletion_cascades_to_encrypted_result(self):
        self.connection.execute(
            "INSERT INTO tasks (task_id, owner_id) VALUES (?, ?)",
            ("task-1", "owner-1"),
        )
        self.connection.execute(
            """INSERT INTO task_results
               (task_id, owner_id, nonce, result_ciphertext, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            ("task-1", "owner-1", b"n" * 12, b"ciphertext", "2026-12-28T00:00:00Z"),
        )
        self.connection.execute("DELETE FROM tasks WHERE task_id = ?", ("task-1",))
        remaining = self.connection.execute(
            "SELECT task_id FROM task_results"
        ).fetchone()
        self.assertIsNone(remaining)


if __name__ == "__main__":
    unittest.main()

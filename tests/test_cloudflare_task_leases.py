from __future__ import annotations

import sqlite3
import unittest
from unittest.mock import AsyncMock, patch
from datetime import datetime, timedelta, timezone

from backend.app.tasks.state import TaskStatus
from cloudflare.src.task_repository import D1TaskRepository, TaskLeaseError


class SQLiteD1:
    """Transactional SQLite stand-in exercising the D1 repository SQL."""
    def __init__(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript("""
            CREATE TABLE tasks (
              task_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, title TEXT NOT NULL,
              data_class TEXT NOT NULL, status TEXT NOT NULL, version INTEGER NOT NULL,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE task_events (
              event_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, from_status TEXT,
              to_status TEXT NOT NULL, occurred_at TEXT NOT NULL, reason TEXT
            );
            CREATE TABLE task_leases (
              task_id TEXT PRIMARY KEY, worker_id TEXT NOT NULL,
              token_digest TEXT NOT NULL, expires_at TEXT NOT NULL
            );
            CREATE TABLE task_inputs (
              task_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, nonce BLOB NOT NULL,
              instruction_ciphertext BLOB NOT NULL, created_at TEXT NOT NULL
            );
        """)

    async def batch(self, statements):
        results = []
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            for sql, params in statements:
                cursor = self.connection.execute(sql, tuple(params))
                results.append({"meta": {"changes": max(cursor.rowcount, 0)}})
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise
        return results

    async def execute(self, sql, params=()):
        cursor = self.connection.execute(sql, tuple(params))
        self.connection.commit()
        return {"meta": {"changes": max(cursor.rowcount, 0)}}

    async def fetch_one(self, sql, params=()):
        row = self.connection.execute(sql, tuple(params)).fetchone()
        return dict(row) if row is not None else None

    async def fetch_all(self, sql, params=()):
        return [dict(row) for row in self.connection.execute(sql, tuple(params)).fetchall()]


class D1TaskLeaseTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SQLiteD1()
        self.repo = D1TaskRepository(self.db)
        self.now = datetime.now(timezone.utc) + timedelta(seconds=2)

    async def test_task_instruction_is_persisted_only_as_ciphertext(self):
        plaintext = "private instructions that must not be stored as text"
        with patch(
            "cloudflare.src.task_repository.encrypt_task_input",
            new=AsyncMock(return_value=(b"nonce-bytes", b"authenticated-ciphertext")),
        ):
            task = await self.repo.create_with_input(
                "encrypted task", plaintext, owner_id="owner-a",
                encryption_key="test-key-material",
            )
        row = await self.db.fetch_one(
            "SELECT owner_id, nonce, instruction_ciphertext FROM task_inputs WHERE task_id = ?",
            (task.task_id,),
        )
        self.assertEqual(row["owner_id"], "owner-a")
        self.assertEqual(row["nonce"], b"nonce-bytes")
        self.assertEqual(row["instruction_ciphertext"], b"authenticated-ciphertext")
        self.assertNotIn(plaintext.encode(), row["instruction_ciphertext"])

    async def test_claim_is_exclusive_and_persists_only_token_digest(self):
        task = await self.repo.create("exclusive", owner_id="owner-a")
        claim = await self.repo.claim_next("worker-a", now=self.now)
        self.assertIsNotNone(claim)
        self.assertEqual(claim.task.task_id, task.task_id)
        self.assertEqual(claim.task.status, TaskStatus.PLANNING)
        stored = await self.db.fetch_one(
            "SELECT token_digest FROM task_leases WHERE task_id = ?", (task.task_id,)
        )
        self.assertNotEqual(stored["token_digest"], claim.token)
        self.assertIsNone(await self.repo.claim_next("worker-b", now=self.now))
        self.assertEqual(len(claim.task.events), 2)

    async def test_heartbeat_requires_live_matching_worker_and_token(self):
        await self.repo.create("heartbeat", owner_id="owner-a")
        claim = await self.repo.claim_next("worker-a", now=self.now)
        self.assertIsNone(await self.repo.heartbeat(
            claim.task.task_id, "worker-b", claim.token, now=self.now
        ))
        self.assertIsNone(await self.repo.heartbeat(
            claim.task.task_id, "worker-a", "wrong-token", now=self.now
        ))
        renewed = await self.repo.heartbeat(
            claim.task.task_id, "worker-a", claim.token,
            lease_ttl=timedelta(minutes=5), now=self.now,
        )
        self.assertEqual(renewed, self.now + timedelta(minutes=5))

    async def test_expired_running_lease_recovers_through_paused_to_planning(self):
        await self.repo.create("recover", owner_id="owner-a")
        claim = await self.repo.claim_next("worker-a", now=self.now)
        running = await self.repo.transition_claimed(
            claim.task.task_id, TaskStatus.RUNNING, owner_id="owner-a",
            worker_id="worker-a", token=claim.token,
            expected_version=claim.task.version, now=self.now,
        )
        later = self.now + timedelta(minutes=3)
        recovered = await self.repo.claim_next("worker-b", now=later)
        self.assertEqual(recovered.task.task_id, running.task_id)
        self.assertEqual(recovered.task.status, TaskStatus.PLANNING)
        self.assertEqual(
            [event.to_status for event in recovered.task.events[-2:]],
            [TaskStatus.PAUSED, TaskStatus.PLANNING],
        )

    async def test_transition_claimed_rejects_wrong_token_and_releases_terminal_lease(self):
        await self.repo.create("finish", owner_id="owner-a")
        claim = await self.repo.claim_next("worker-a", now=self.now)
        with self.assertRaises(TaskLeaseError):
            await self.repo.transition_claimed(
                claim.task.task_id, TaskStatus.RUNNING, owner_id="owner-a",
                worker_id="worker-a", token="wrong", expected_version=claim.task.version,
                now=self.now,
            )
        finished = await self.repo.transition_claimed(
            claim.task.task_id, TaskStatus.RUNNING, owner_id="owner-a",
            worker_id="worker-a", token=claim.token, expected_version=claim.task.version,
            now=self.now,
        )
        finished = await self.repo.transition_claimed(
            claim.task.task_id, TaskStatus.SUCCEEDED, owner_id="owner-a",
            worker_id="worker-a", token=claim.token, expected_version=finished.version,
            now=self.now,
        )
        self.assertEqual(finished.status, TaskStatus.SUCCEEDED)
        self.assertIsNone(await self.db.fetch_one(
            "SELECT task_id FROM task_leases WHERE task_id = ?", (claim.task.task_id,)
        ))

    async def test_expired_lease_cannot_heartbeat_or_transition(self):
        await self.repo.create("expired", owner_id="owner-a")
        claim = await self.repo.claim_next("worker-a", now=self.now)
        expired_at = claim.expires_at + timedelta(seconds=1)
        self.assertIsNone(await self.repo.heartbeat(
            claim.task.task_id, "worker-a", claim.token, now=expired_at
        ))
        with self.assertRaises(TaskLeaseError):
            await self.repo.transition_claimed(
                claim.task.task_id, TaskStatus.RUNNING, owner_id="owner-a",
                worker_id="worker-a", token=claim.token,
                expected_version=claim.task.version, now=expired_at,
            )


if __name__ == "__main__":
    unittest.main()

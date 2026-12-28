"""Async D1 task repository for Cloudflare Workers.

All multi-row lifecycle writes use D1 batch transactions. Lease secrets are
returned once to the claimant; only SHA-256 digests are persisted.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

try:
    from .task_state import (
        TaskEvent, TaskRecord, TaskStatus, TaskVersionConflict, TERMINAL_STATUSES,
    )
    from .crypto import decrypt_task_input, encrypt_task_input
    from .d1 import D1Database
except ImportError:  # Cloudflare Worker loads src modules from the entrypoint directory.
    from task_state import (
        TaskEvent, TaskRecord, TaskStatus, TaskVersionConflict, TERMINAL_STATUSES,
    )
    from crypto import decrypt_task_input, encrypt_task_input
    from d1 import D1Database


class TaskLeaseError(RuntimeError):
    """A worker does not hold a live lease for the requested task."""


class TaskCapacityExceeded(RuntimeError):
    """Reserved for parity with the local repository's queue limits."""


@dataclass(frozen=True, slots=True)
class TaskLeaseClaim:
    task: TaskRecord
    owner_id: str
    worker_id: str
    token: str
    expires_at: datetime


class D1TaskRepository:
    def __init__(self, database: D1Database) -> None:
        self._db = database

    @staticmethod
    def _now(value: datetime | None) -> datetime:
        current = value or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        return current.astimezone(timezone.utc)

    @staticmethod
    def _digest(token: str) -> str:
        if not isinstance(token, str) or not token:
            raise ValueError("lease token must not be empty")
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    @staticmethod
    def _changes(result: Any) -> int:
        if isinstance(result, dict):
            meta = result.get("meta") or {}
            return int(meta.get("changes", 0))
        meta = getattr(result, "meta", None)
        if meta is not None:
            meta = meta.to_py() if callable(getattr(meta, "to_py", None)) else meta
            return int(meta.get("changes", 0))
        return 0

    @staticmethod
    def _record(row: dict[str, Any], event_rows: list[dict[str, Any]]) -> TaskRecord:
        events = tuple(
            TaskEvent(
                event_id=str(item["event_id"]), task_id=str(item["task_id"]),
                from_status=TaskStatus(item["from_status"]) if item["from_status"] else None,
                to_status=TaskStatus(item["to_status"]),
                occurred_at=datetime.fromisoformat(str(item["occurred_at"])),
                reason=item.get("reason"),
            )
            for item in event_rows
        )
        return TaskRecord(
            task_id=str(row["task_id"]), title=str(row["title"]),
            data_class=str(row["data_class"]), status=TaskStatus(row["status"]),
            version=int(row["version"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])), events=events,
        )

    @staticmethod
    def _event_params(event: TaskEvent) -> tuple[Any, ...]:
        return (
            event.event_id, event.task_id,
            event.from_status.value if event.from_status else None,
            event.to_status.value, event.occurred_at.isoformat(), event.reason,
        )

    async def _events(self, task_id: str) -> list[dict[str, Any]]:
        return await self._db.fetch_all(
            """SELECT event_id, task_id, from_status, to_status, occurred_at, reason
               FROM task_events WHERE task_id = ? ORDER BY rowid""",
            (task_id,),
        )

    async def create(
        self, title: str, *, owner_id: str, data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
    ) -> TaskRecord:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        task = TaskRecord.create(title, data_class=data_class, initial_status=initial_status)
        await self._db.batch([
            ("""INSERT INTO tasks
                (task_id, owner_id, title, data_class, status, version, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
             (task.task_id, owner_id, task.title, task.data_class, task.status.value,
              task.version, task.created_at.isoformat(), task.updated_at.isoformat())),
            ("""INSERT INTO task_events
                (event_id, task_id, from_status, to_status, occurred_at, reason)
                VALUES (?, ?, ?, ?, ?, ?)""", self._event_params(task.events[0])),
        ])
        return task

    async def create_with_input(
        self, title: str, instruction: str, *, owner_id: str,
        encryption_key: str, data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
    ) -> TaskRecord:
        """Atomically persist a task and its AES-GCM-encrypted instruction."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        task = TaskRecord.create(title, data_class=data_class, initial_status=initial_status)
        nonce, ciphertext = await encrypt_task_input(
            instruction, key_b64=encryption_key, owner_id=owner_id, task_id=task.task_id
        )
        await self._db.batch([
            ("""INSERT INTO tasks
                (task_id, owner_id, title, data_class, status, version, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
             (task.task_id, owner_id, task.title, task.data_class, task.status.value,
              task.version, task.created_at.isoformat(), task.updated_at.isoformat())),
            ("""INSERT INTO task_events
                (event_id, task_id, from_status, to_status, occurred_at, reason)
                VALUES (?, ?, ?, ?, ?, ?)""", self._event_params(task.events[0])),
            ("""INSERT INTO task_inputs
                (task_id, owner_id, nonce, instruction_ciphertext, created_at)
                VALUES (?, ?, ?, ?, ?)""",
             (task.task_id, owner_id, nonce, ciphertext, task.created_at.isoformat())),
        ])
        return task

    async def get_input(
        self, task_id: str, *, owner_id: str, encryption_key: str
    ) -> str | None:
        """Load and decrypt an instruction only for its owning task owner."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        row = await self._db.fetch_one(
            "SELECT nonce, instruction_ciphertext FROM task_inputs WHERE task_id = ? AND owner_id = ?",
            (task_id, owner_id),
        )
        if row is None:
            return None
        return await decrypt_task_input(
            bytes(row["nonce"]), bytes(row["instruction_ciphertext"]),
            key_b64=encryption_key, owner_id=owner_id, task_id=task_id,
        )

    async def reserve_scheduled_slot(
        self, *, max_per_day: int = 5, now: datetime | None = None
    ) -> bool:
        """Atomically reserve one conservative scheduled task slot for a UTC day."""
        if isinstance(max_per_day, bool) or not isinstance(max_per_day, int) or not 1 <= max_per_day <= 5:
            raise ValueError("max_per_day must be between 1 and 5")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        budget_day = current.astimezone(timezone.utc).date().isoformat()
        results = await self._db.batch([
            ("""INSERT INTO scheduled_task_budget (budget_day, tasks_started, updated_at)
                VALUES (?, 1, ?)
                ON CONFLICT(budget_day) DO UPDATE SET
                  tasks_started = scheduled_task_budget.tasks_started + 1,
                  updated_at = excluded.updated_at
                WHERE scheduled_task_budget.tasks_started < ?""",
             (budget_day, current.astimezone(timezone.utc).isoformat(), max_per_day)),
        ])
        return bool(results and self._changes(results[0]) == 1)

    async def save_result(
        self, task_id: str, result: str, *, owner_id: str, encryption_key: str
    ) -> None:
        """Persist a task artifact as owner-bound AES-GCM ciphertext."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        if not isinstance(result, str) or not result.strip() or len(result) > 16_000:
            raise ValueError("task result must contain 1..16000 characters")
        result_scope = f"result:{task_id}"
        nonce, ciphertext = await encrypt_task_input(
            result, key_b64=encryption_key, owner_id=owner_id, task_id=result_scope
        )
        results = await self._db.batch([
            ("""INSERT INTO task_results
                (task_id, owner_id, nonce, result_ciphertext, created_at)
                SELECT task_id, ?, ?, ?, ? FROM tasks
                WHERE task_id = ? AND owner_id = ?
                ON CONFLICT(task_id) DO UPDATE SET
                  nonce = excluded.nonce,
                  result_ciphertext = excluded.result_ciphertext,
                  created_at = excluded.created_at
                WHERE task_results.owner_id = excluded.owner_id""",
             (owner_id, nonce, ciphertext, datetime.now(timezone.utc).isoformat(),
              task_id, owner_id)),
        ])
        if not results or self._changes(results[0]) != 1:
            raise TaskLeaseError("task result could not be stored for its owner")

    async def get_result(
        self, task_id: str, *, owner_id: str, encryption_key: str
    ) -> str | None:
        """Decrypt a result only for its owning task owner."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        row = await self._db.fetch_one(
            """SELECT nonce, result_ciphertext FROM task_results
               WHERE task_id = ? AND owner_id = ?""",
            (task_id, owner_id),
        )
        if row is None:
            return None
        return await decrypt_task_input(
            bytes(row["nonce"]), bytes(row["result_ciphertext"]),
            key_b64=encryption_key, owner_id=owner_id,
            task_id=f"result:{task_id}",
        )

    async def get(self, task_id: str, *, owner_id: str) -> TaskRecord | None:
        row = await self._db.fetch_one(
            "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?", (task_id, owner_id)
        )
        return None if row is None else self._record(row, await self._events(task_id))

    async def list_for_owner(
        self, *, owner_id: str, limit: int = 50, offset: int = 0
    ) -> tuple[TaskRecord, ...]:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        if not 1 <= limit <= 101 or offset < 0:
            raise ValueError("limit must be 1..101 and offset must be non-negative")
        rows = await self._db.fetch_all(
            """SELECT * FROM tasks WHERE owner_id = ?
               ORDER BY updated_at DESC, task_id DESC LIMIT ? OFFSET ?""",
            (owner_id, limit, offset),
        )
        records: list[TaskRecord] = []
        for row in rows:
            event_rows = await self._events(str(row["task_id"]))
            records.append(self._record(row, event_rows))
        return tuple(records)

    async def cancel_obvious_conversational_tasks(self, owner_id: str) -> int:
        """Cancel only exact casual-chat titles accidentally queued by the old client."""
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        junk_titles = (
            "hi", "hello", "hey", "hey there", "hello there",
            "are you active?", "what can you do", "what can you do?",
            "good morning", "good afternoon", "good evening", "thanks",
            "thank you", "ping", "test",
        )
        placeholders = ", ".join("?" for _ in junk_titles)
        rows = await self._db.fetch_all(
            f"""SELECT task_id, version FROM tasks
                WHERE owner_id = ? AND status = ? AND lower(trim(title)) IN ({placeholders})
                ORDER BY created_at LIMIT 50""",
            (owner_id, TaskStatus.QUEUED.value, *junk_titles),
        )
        cancelled = 0
        for row in rows:
            try:
                updated = await self.transition(
                    str(row["task_id"]), TaskStatus.CANCELLED,
                    owner_id=owner_id, expected_version=int(row["version"]),
                    reason="cleanup: casual conversation was incorrectly queued as a task",
                )
                cancelled += int(updated is not None)
            except TaskVersionConflict:
                # A concurrent worker claimed or changed it; never override that state.
                continue
        return cancelled

    async def transition(
        self, task_id: str, target: TaskStatus, *, owner_id: str,
        expected_version: int, reason: str | None = None,
    ) -> TaskRecord | None:
        current = await self.get(task_id, owner_id=owner_id)
        if current is None:
            return None
        updated = current.transition(target, expected_version=expected_version, reason=reason)
        statements = [
            ("""UPDATE tasks SET status = ?, version = ?, updated_at = ?
                WHERE task_id = ? AND owner_id = ? AND version = ?""",
             (updated.status.value, updated.version, updated.updated_at.isoformat(),
              task_id, owner_id, expected_version)),
            ("""INSERT INTO task_events
                (event_id, task_id, from_status, to_status, occurred_at, reason)
                SELECT ?, ?, ?, ?, ?, ? FROM tasks
                WHERE task_id = ? AND owner_id = ? AND version = ?""",
             self._event_params(updated.events[-1]) + (task_id, owner_id, updated.version)),
        ]
        if target in TERMINAL_STATUSES or target in {
            TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.PAUSED,
        }:
            statements.append(("DELETE FROM task_leases WHERE task_id = ?", (task_id,)))
        results = await self._db.batch(statements)
        if not results or self._changes(results[0]) != 1:
            raise TaskVersionConflict("task changed during transition")
        return updated

    async def has_runnable_task(self, *, now: datetime | None = None) -> bool:
        """Check for an executable queued task using D1 SQL only; no model call."""
        current = self._now(now).isoformat()
        row = await self._db.fetch_one(
            """SELECT 1 AS available
               FROM tasks t
               INNER JOIN task_inputs i
                 ON i.task_id = t.task_id AND i.owner_id = t.owner_id
               WHERE t.status IN (?, ?, ?)
                 AND NOT EXISTS (
                   SELECT 1 FROM task_leases l
                   WHERE l.task_id = t.task_id AND l.expires_at > ?
                 )
               LIMIT 1""",
            (TaskStatus.QUEUED.value, TaskStatus.PLANNING.value,
             TaskStatus.RUNNING.value, current),
        )
        return row is not None

    async def claim_next(
        self, worker_id: str, *, lease_ttl: timedelta = timedelta(minutes=2),
        now: datetime | None = None,
    ) -> TaskLeaseClaim | None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id must not be empty")
        if lease_ttl.total_seconds() <= 0:
            raise ValueError("lease_ttl must be positive")
        current = self._now(now)
        expiry = current + lease_ttl
        stamp = current.isoformat()
        token = secrets.token_urlsafe(32)
        digest = self._digest(token)
        # The lease upsert is the arbitration point. D1 batch serializes this
        # statement with the following status/event updates, preventing two
        # workers from acquiring the same unexpired lease.
        statements: list[tuple[str, tuple[Any, ...]]] = [
            ("""INSERT INTO task_leases (task_id, worker_id, token_digest, expires_at)
                SELECT task_id, ?, ?, ? FROM tasks
                WHERE task_id = (
                  SELECT t.task_id FROM tasks t
                  LEFT JOIN task_leases l ON l.task_id = t.task_id
                  WHERE t.status IN (?, ?, ?)
                    AND (l.task_id IS NULL OR l.expires_at <= ?)
                  ORDER BY t.created_at, t.task_id LIMIT 1
                )
                ON CONFLICT(task_id) DO UPDATE SET
                  worker_id = excluded.worker_id,
                  token_digest = excluded.token_digest,
                  expires_at = excluded.expires_at
                WHERE task_leases.expires_at <= ?""",
             (worker_id, digest, expiry.isoformat(), TaskStatus.QUEUED.value,
              TaskStatus.PLANNING.value, TaskStatus.RUNNING.value, stamp, stamp)),
        ]
        task_subquery = "SELECT task_id FROM task_leases WHERE worker_id = ? AND token_digest = ?"
        # queued -> planning
        statements.extend([
            (f"""UPDATE tasks SET status = ?, version = version + 1, updated_at = ?
                 WHERE task_id = ({task_subquery}) AND status = ?""",
             (TaskStatus.PLANNING.value, stamp, worker_id, digest, TaskStatus.QUEUED.value)),
            (f"""INSERT INTO task_events
                 (event_id, task_id, from_status, to_status, occurred_at, reason)
                 SELECT ?, task_id, ?, ?, ?, ? FROM tasks
                 WHERE task_id = ({task_subquery}) AND status = ?
                   AND updated_at = ? AND changes() = 1""",
             (str(uuid4()), TaskStatus.QUEUED.value, TaskStatus.PLANNING.value, stamp,
              "claimed by worker", worker_id, digest, TaskStatus.PLANNING.value, stamp)),
            # expired running task -> paused -> planning, preserving recovery history
            (f"""UPDATE tasks SET status = ?, version = version + 1, updated_at = ?
                 WHERE task_id = ({task_subquery}) AND status = ?""",
             (TaskStatus.PAUSED.value, stamp, worker_id, digest, TaskStatus.RUNNING.value)),
            (f"""INSERT INTO task_events
                 (event_id, task_id, from_status, to_status, occurred_at, reason)
                 SELECT ?, task_id, ?, ?, ?, ? FROM tasks
                 WHERE task_id = ({task_subquery}) AND status = ? AND updated_at = ? AND changes() = 1""",
             (str(uuid4()), TaskStatus.RUNNING.value, TaskStatus.PAUSED.value, stamp,
              "worker lease expired; execution requires recovery", worker_id, digest,
              TaskStatus.PAUSED.value, stamp)),
            (f"""UPDATE tasks SET status = ?, version = version + 1, updated_at = ?
                 WHERE task_id = ({task_subquery}) AND status = ?""",
             (TaskStatus.PLANNING.value, stamp, worker_id, digest, TaskStatus.PAUSED.value)),
            (f"""INSERT INTO task_events
                 (event_id, task_id, from_status, to_status, occurred_at, reason)
                 SELECT ?, task_id, ?, ?, ?, ? FROM tasks
                 WHERE task_id = ({task_subquery}) AND status = ? AND updated_at = ? AND changes() = 1""",
             (str(uuid4()), TaskStatus.PAUSED.value, TaskStatus.PLANNING.value, stamp,
              "reclaimed by worker after lease expiry", worker_id, digest,
              TaskStatus.PLANNING.value, stamp)),
        ])
        await self._db.batch(statements)
        lease = await self._db.fetch_one(
            "SELECT task_id, expires_at FROM task_leases WHERE worker_id = ? AND token_digest = ?",
            (worker_id, digest),
        )
        if lease is None:
            return None
        row = await self._db.fetch_one(
            "SELECT * FROM tasks WHERE task_id = ?", (lease["task_id"],)
        )
        if row is None:
            await self.release_claim(str(lease["task_id"]), worker_id, token)
            return None
        task = self._record(row, await self._events(str(lease["task_id"])))
        return TaskLeaseClaim(
            task=task, owner_id=str(row["owner_id"]), worker_id=worker_id,
            token=token, expires_at=datetime.fromisoformat(str(lease["expires_at"])),
        )

    async def heartbeat(
        self, task_id: str, worker_id: str, token: str, *,
        lease_ttl: timedelta = timedelta(minutes=2), now: datetime | None = None,
    ) -> datetime | None:
        if lease_ttl.total_seconds() <= 0:
            raise ValueError("lease_ttl must be positive")
        current = self._now(now)
        expiry = current + lease_ttl
        result = await self._db.execute(
            """UPDATE task_leases SET expires_at = ?
               WHERE task_id = ? AND worker_id = ? AND token_digest = ? AND expires_at > ?""",
            (expiry.isoformat(), task_id, worker_id, self._digest(token), current.isoformat()),
        )
        return expiry if self._changes(result) == 1 else None

    async def release_claim(self, task_id: str, worker_id: str, token: str) -> bool:
        result = await self._db.execute(
            "DELETE FROM task_leases WHERE task_id = ? AND worker_id = ? AND token_digest = ?",
            (task_id, worker_id, self._digest(token)),
        )
        return self._changes(result) == 1

    async def transition_claimed(
        self, task_id: str, target: TaskStatus, *, owner_id: str, worker_id: str,
        token: str, expected_version: int, reason: str | None = None,
        now: datetime | None = None,
    ) -> TaskRecord | None:
        current_time = self._now(now)
        digest = self._digest(token)
        lease = await self._db.fetch_one(
            """SELECT token_digest, expires_at FROM task_leases
               WHERE task_id = ? AND worker_id = ?""", (task_id, worker_id),
        )
        if (lease is None or current_time >= datetime.fromisoformat(str(lease["expires_at"]))
                or not hmac.compare_digest(str(lease["token_digest"]), digest)):
            raise TaskLeaseError("worker does not hold a valid task lease")
        current = await self.get(task_id, owner_id=owner_id)
        if current is None:
            return None
        updated = current.transition(target, expected_version=expected_version, reason=reason)
        # Lease predicates are repeated in the write itself to close the
        # validation/write race. The event is inserted only if that update won.
        guard = """EXISTS (SELECT 1 FROM task_leases
                   WHERE task_id = ? AND worker_id = ? AND token_digest = ? AND expires_at > ?)"""
        statements: list[tuple[str, tuple[Any, ...]]] = [
            (f"""UPDATE tasks SET status = ?, version = ?, updated_at = ?
                 WHERE task_id = ? AND owner_id = ? AND version = ? AND {guard}""",
             (updated.status.value, updated.version, updated.updated_at.isoformat(),
              task_id, owner_id, expected_version, task_id, worker_id, digest,
              current_time.isoformat())),
            (f"""INSERT INTO task_events
                 (event_id, task_id, from_status, to_status, occurred_at, reason)
                 SELECT ?, ?, ?, ?, ?, ? FROM tasks
                 WHERE task_id = ? AND owner_id = ? AND version = ?
                   AND {guard}""",
             self._event_params(updated.events[-1])
             + (task_id, owner_id, updated.version, task_id, worker_id, digest,
                current_time.isoformat())),
        ]
        if target in TERMINAL_STATUSES or target in {
            TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.PAUSED,
        }:
            statements.append((
                f"DELETE FROM task_leases WHERE task_id = ? AND worker_id = ? AND token_digest = ?",
                (task_id, worker_id, digest),
            ))
        results = await self._db.batch(statements)
        if not results or self._changes(results[0]) != 1:
            raise TaskVersionConflict("task changed or lease expired during transition")
        return updated

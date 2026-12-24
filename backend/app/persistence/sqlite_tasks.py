"""SQLite task repository for local, single-instance development.

SQLite is deliberately scoped to local/single-process use. A production
multi-instance deployment must use a transactional shared database adapter.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.tasks.state import (
    TaskEvent,
    TaskRecord,
    TaskStatus,
    TaskVersionConflict,
    TERMINAL_STATUSES,
)


class TaskLeaseError(RuntimeError):
    pass


class TaskCapacityExceeded(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TaskLeaseClaim:
    task: TaskRecord
    owner_id: str
    worker_id: str
    token: str
    expires_at: datetime


class SQLiteTaskRepository:
    def __init__(self, database_path: str | Path) -> None:
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database; repository operations open separate connections")
        database_file = Path(self._path)
        if database_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        database_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._initialize()
        database_file.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            if connection.in_transaction:
                connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    data_class TEXT NOT NULL DEFAULT 'confidential',
                    status TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_owner_updated
                    ON tasks(owner_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS task_events (
                    event_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
                    from_status TEXT,
                    to_status TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    reason TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_task_events_task_time
                    ON task_events(task_id, occurred_at);
                CREATE TABLE IF NOT EXISTS task_leases (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
                    worker_id TEXT NOT NULL,
                    token_digest TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_task_leases_expiry
                    ON task_leases(expires_at);
            """)
            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(tasks)")
            }
            if "data_class" not in columns:
                connection.execute(
                    "ALTER TABLE tasks ADD COLUMN data_class TEXT NOT NULL DEFAULT 'confidential'"
                )

    def create(
        self,
        title: str,
        *,
        owner_id: str,
        data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
    ) -> TaskRecord:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        task = TaskRecord.create(
            title, data_class=data_class, initial_status=initial_status
        )
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO tasks
                   (task_id, owner_id, title, data_class, status, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.task_id, owner_id, task.title, task.data_class, task.status.value,
                    task.version, task.created_at.isoformat(), task.updated_at.isoformat(),
                ),
            )
            self._insert_event(connection, task.events[0])
        return task

    def create_with_limits(
        self,
        title: str,
        *,
        owner_id: str,
        max_active_tasks: int = 10,
        max_created_per_minute: int = 5,
        data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
        now: datetime | None = None,
    ) -> TaskRecord:
        """Atomically enforce per-owner queue and submission limits."""
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        if max_active_tasks <= 0 or max_created_per_minute <= 0:
            raise ValueError("task limits must be positive")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        cutoff = (current - timedelta(minutes=1)).isoformat()
        terminal = tuple(status.value for status in TERMINAL_STATUSES)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            active_count = connection.execute(
                """SELECT COUNT(*) FROM tasks
                   WHERE owner_id = ? AND status NOT IN (?, ?, ?)""",
                (owner_id, *terminal),
            ).fetchone()[0]
            if active_count >= max_active_tasks:
                raise TaskCapacityExceeded("active task capacity reached")
            recent_count = connection.execute(
                """SELECT COUNT(*) FROM tasks
                   WHERE owner_id = ? AND created_at >= ?""",
                (owner_id, cutoff),
            ).fetchone()[0]
            if recent_count >= max_created_per_minute:
                raise TaskCapacityExceeded("task submission rate limit reached")
            task = TaskRecord.create(
                title, data_class=data_class, initial_status=initial_status
            )
            connection.execute(
                """INSERT INTO tasks
                   (task_id, owner_id, title, data_class, status, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.task_id, owner_id, task.title, task.data_class, task.status.value,
                    task.version, task.created_at.isoformat(), task.updated_at.isoformat(),
                ),
            )
            self._insert_event(connection, task.events[0])
        return task

    def get(self, task_id: str, *, owner_id: str) -> TaskRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            events = connection.execute(
                """SELECT * FROM task_events WHERE task_id = ?
                   ORDER BY occurred_at, event_id""",
                (task_id,),
            ).fetchall()
        return self._to_record(row, events)

    def list_for_owner(self, *, owner_id: str, limit: int = 50, offset: int = 0) -> tuple[TaskRecord, ...]:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        if not 1 <= limit <= 101 or offset < 0:
            raise ValueError("limit must be 1..101 and offset must be non-negative")
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM tasks WHERE owner_id = ?
                   ORDER BY updated_at DESC, task_id DESC LIMIT ? OFFSET ?""",
                (owner_id, limit, offset),
            ).fetchall()
            if not rows:
                return ()
            task_ids = [row["task_id"] for row in rows]
            placeholders = ",".join("?" for _ in task_ids)
            event_rows = connection.execute(
                f"""SELECT * FROM task_events WHERE task_id IN ({placeholders})
                    ORDER BY occurred_at, event_id""",
                task_ids,
            ).fetchall()
        events_by_task: dict[str, list[sqlite3.Row]] = {task_id: [] for task_id in task_ids}
        for event in event_rows:
            events_by_task[event["task_id"]].append(event)
        return tuple(self._to_record(row, events_by_task[row["task_id"]]) for row in rows)

    def claim_next(self, worker_id: str, *, lease_ttl: timedelta = timedelta(minutes=2),
                   now: datetime | None = None) -> TaskLeaseClaim | None:
        if not isinstance(worker_id, str) or not worker_id.strip():
            raise ValueError("worker_id must not be empty")
        if lease_ttl.total_seconds() <= 0:
            raise ValueError("lease_ttl must be positive")
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        token = secrets.token_urlsafe(32)
        token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = current_time + lease_ttl
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT t.* FROM tasks t LEFT JOIN task_leases l ON l.task_id = t.task_id
                   WHERE t.status IN (?, ?, ?) AND (l.task_id IS NULL OR l.expires_at <= ?)
                   ORDER BY t.created_at, t.task_id LIMIT 1""",
                (TaskStatus.QUEUED.value, TaskStatus.PLANNING.value, TaskStatus.RUNNING.value,
                 current_time.isoformat()),
            ).fetchone()
            if row is None:
                return None
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY occurred_at, event_id",
                (row["task_id"],),
            ).fetchall()
            task = self._to_record(row, event_rows)
            if task.status is TaskStatus.RUNNING:
                task = task.transition(TaskStatus.PAUSED, expected_version=task.version,
                                       reason="worker lease expired; execution requires recovery")
                connection.execute(
                    "UPDATE tasks SET status = ?, version = ?, updated_at = ? WHERE task_id = ? AND version = ?",
                    (task.status.value, task.version, task.updated_at.isoformat(), task.task_id, task.version - 1),
                )
                self._insert_event(connection, task.events[-1])
                task = task.transition(TaskStatus.PLANNING, expected_version=task.version,
                                       reason="reclaimed by worker after lease expiry")
                connection.execute(
                    "UPDATE tasks SET status = ?, version = ?, updated_at = ? WHERE task_id = ? AND version = ?",
                    (task.status.value, task.version, task.updated_at.isoformat(), task.task_id, task.version - 1),
                )
                self._insert_event(connection, task.events[-1])
            elif task.status is TaskStatus.QUEUED:
                task = task.transition(TaskStatus.PLANNING, expected_version=task.version,
                                       reason="claimed by worker")
                connection.execute(
                    "UPDATE tasks SET status = ?, version = ?, updated_at = ? WHERE task_id = ? AND version = ?",
                    (task.status.value, task.version, task.updated_at.isoformat(), task.task_id, task.version - 1),
                )
                self._insert_event(connection, task.events[-1])
            connection.execute(
                """INSERT INTO task_leases (task_id, worker_id, token_digest, expires_at)
                   VALUES (?, ?, ?, ?) ON CONFLICT(task_id) DO UPDATE SET
                   worker_id = excluded.worker_id, token_digest = excluded.token_digest,
                   expires_at = excluded.expires_at""",
                (task.task_id, worker_id, token_digest, expires_at.isoformat()),
            )
        return TaskLeaseClaim(task, row["owner_id"], worker_id, token, expires_at)

    def heartbeat(self, task_id: str, worker_id: str, token: str, *,
                  lease_ttl: timedelta = timedelta(minutes=2),
                  now: datetime | None = None) -> datetime | None:
        if lease_ttl.total_seconds() <= 0:
            raise ValueError("lease_ttl must be positive")
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = current_time + lease_ttl
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM task_leases WHERE task_id = ? AND worker_id = ?",
                (task_id, worker_id),
            ).fetchone()
            if (row is None or current_time >= datetime.fromisoformat(row["expires_at"])
                    or not hmac.compare_digest(row["token_digest"], digest)):
                return None
            connection.execute("UPDATE task_leases SET expires_at = ? WHERE task_id = ? AND worker_id = ?",
                               (expires_at.isoformat(), task_id, worker_id))
        return expires_at

    def release_claim(self, task_id: str, worker_id: str, token: str) -> bool:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM task_leases WHERE task_id = ? AND worker_id = ? AND token_digest = ?",
                (task_id, worker_id, digest),
            )
        return cursor.rowcount == 1

    def transition_claimed(self, task_id: str, target: TaskStatus, *, owner_id: str,
                           worker_id: str, token: str, expected_version: int,
                           reason: str | None = None, now: datetime | None = None) -> TaskRecord | None:
        current_time = now or datetime.now(timezone.utc)
        if current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            lease = connection.execute(
                "SELECT * FROM task_leases WHERE task_id = ? AND worker_id = ?",
                (task_id, worker_id),
            ).fetchone()
            if (lease is None or current_time >= datetime.fromisoformat(lease["expires_at"])
                    or not hmac.compare_digest(lease["token_digest"], digest)):
                raise TaskLeaseError("worker does not hold a valid task lease")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?", (task_id, owner_id)
            ).fetchone()
            if row is None:
                return None
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY occurred_at, event_id",
                (task_id,),
            ).fetchall()
            current = self._to_record(row, event_rows)
            updated = current.transition(target, expected_version=expected_version, reason=reason)
            cursor = connection.execute(
                """UPDATE tasks SET status = ?, version = ?, updated_at = ?
                   WHERE task_id = ? AND owner_id = ? AND version = ?""",
                (updated.status.value, updated.version, updated.updated_at.isoformat(),
                 task_id, owner_id, expected_version),
            )
            if cursor.rowcount != 1:
                raise TaskVersionConflict("task changed during transition")
            self._insert_event(connection, updated.events[-1])
            if target in TERMINAL_STATUSES or target in {
                TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.PAUSED,
            }:
                connection.execute("DELETE FROM task_leases WHERE task_id = ?", (task_id,))
        return updated

    def transition(self, task_id: str, target: TaskStatus, *, owner_id: str,
                   expected_version: int, reason: str | None = None) -> TaskRecord | None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?", (task_id, owner_id)
            ).fetchone()
            if row is None:
                return None
            event_rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY occurred_at, event_id",
                (task_id,),
            ).fetchall()
            current = self._to_record(row, event_rows)
            updated = current.transition(target, expected_version=expected_version, reason=reason)
            cursor = connection.execute(
                """UPDATE tasks SET status = ?, version = ?, updated_at = ?
                   WHERE task_id = ? AND owner_id = ? AND version = ?""",
                (updated.status.value, updated.version, updated.updated_at.isoformat(),
                 task_id, owner_id, expected_version),
            )
            if cursor.rowcount != 1:
                raise TaskVersionConflict("task changed during transition")
            self._insert_event(connection, updated.events[-1])
            if target in TERMINAL_STATUSES or target in {
                TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.PAUSED,
            }:
                connection.execute("DELETE FROM task_leases WHERE task_id = ?", (task_id,))
        return updated

    @staticmethod
    def _insert_event(connection: sqlite3.Connection, event: TaskEvent) -> None:
        connection.execute(
            """INSERT INTO task_events
               (event_id, task_id, from_status, to_status, occurred_at, reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (event.event_id, event.task_id, event.from_status.value if event.from_status else None,
             event.to_status.value, event.occurred_at.isoformat(), event.reason),
        )

    @staticmethod
    def _to_record(row: sqlite3.Row, event_rows: list[sqlite3.Row]) -> TaskRecord:
        events = tuple(TaskEvent(
            event_id=item["event_id"], task_id=item["task_id"],
            from_status=TaskStatus(item["from_status"]) if item["from_status"] else None,
            to_status=TaskStatus(item["to_status"]),
            occurred_at=datetime.fromisoformat(item["occurred_at"]), reason=item["reason"],
        ) for item in event_rows)
        return TaskRecord(
            task_id=row["task_id"], title=row["title"], data_class=row["data_class"],
            status=TaskStatus(row["status"]),
            version=row["version"], created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]), events=events,
        )

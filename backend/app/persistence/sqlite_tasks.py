"""SQLite task repository for local, single-instance development.

SQLite is deliberately scoped to local/single-process use. A production
multi-instance deployment must use a transactional shared database adapter.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from backend.app.tasks.state import (
    TaskEvent,
    TaskRecord,
    TaskStatus,
    TaskVersionConflict,
)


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
            """)

    def create(self, title: str, *, owner_id: str) -> TaskRecord:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        task = TaskRecord.create(title)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """INSERT INTO tasks
                   (task_id, owner_id, title, status, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.task_id, owner_id, task.title, task.status.value, task.version,
                    task.created_at.isoformat(), task.updated_at.isoformat(),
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

    def list_for_owner(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[TaskRecord, ...]:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("limit must be 1..100 and offset must be non-negative")
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM tasks WHERE owner_id = ?
                   ORDER BY updated_at DESC, task_id DESC
                   LIMIT ? OFFSET ?""",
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
        return tuple(
            self._to_record(row, events_by_task[row["task_id"]])
            for row in rows
        )

    def transition(
        self,
        task_id: str,
        target: TaskStatus,
        *,
        owner_id: str,
        expected_version: int,
        reason: str | None = None,
    ) -> TaskRecord | None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            event_rows = connection.execute(
                """SELECT * FROM task_events WHERE task_id = ?
                   ORDER BY occurred_at, event_id""",
                (task_id,),
            ).fetchall()
            current = self._to_record(row, event_rows)
            updated = current.transition(
                target,
                expected_version=expected_version,
                reason=reason,
            )
            cursor = connection.execute(
                """UPDATE tasks SET status = ?, version = ?, updated_at = ?
                   WHERE task_id = ? AND owner_id = ? AND version = ?""",
                (
                    updated.status.value, updated.version, updated.updated_at.isoformat(),
                    task_id, owner_id, expected_version,
                ),
            )
            if cursor.rowcount != 1:
                raise TaskVersionConflict("task changed during transition")
            self._insert_event(connection, updated.events[-1])
        return updated

    @staticmethod
    def _insert_event(connection: sqlite3.Connection, event: TaskEvent) -> None:
        connection.execute(
            """INSERT INTO task_events
               (event_id, task_id, from_status, to_status, occurred_at, reason)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                event.event_id, event.task_id,
                event.from_status.value if event.from_status else None,
                event.to_status.value, event.occurred_at.isoformat(), event.reason,
            ),
        )

    @staticmethod
    def _to_record(row: sqlite3.Row, event_rows: list[sqlite3.Row]) -> TaskRecord:
        events = tuple(
            TaskEvent(
                event_id=item["event_id"],
                task_id=item["task_id"],
                from_status=TaskStatus(item["from_status"]) if item["from_status"] else None,
                to_status=TaskStatus(item["to_status"]),
                occurred_at=datetime.fromisoformat(item["occurred_at"]),
                reason=item["reason"],
            )
            for item in event_rows
        )
        return TaskRecord(
            task_id=row["task_id"],
            title=row["title"],
            status=TaskStatus(row["status"]),
            version=row["version"],
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            events=events,
        )

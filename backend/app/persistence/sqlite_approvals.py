"""Persistent one-time approvals bound to exact model tool arguments."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import InvalidTaskTransition, TaskRecord, TaskStatus, TaskVersionConflict


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    CONSUMED = "consumed"
    REJECTED = "rejected"
    EXPIRED = "expired"


class ApprovalError(RuntimeError):
    pass


class ApprovalConflict(ApprovalError):
    pass


@dataclass(frozen=True, slots=True)
class ApprovalRecord:
    approval_id: str
    task_id: str
    owner_id: str
    tool_name: str
    call_id: str
    arguments_digest: str
    status: ApprovalStatus
    created_at: datetime
    expires_at: datetime
    approved_at: datetime | None
    consumed_at: datetime | None


def _arguments_digest(arguments: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(arguments), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError("approval arguments must be JSON-compatible") from None
    return hashlib.sha256(encoded).hexdigest()


class SQLiteApprovalRepository:
    """Owner-scoped approval records with atomic approve and one-time consume."""

    def __init__(self, database_path: str | Path) -> None:
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for approvals")
        path = Path(self._path)
        if path.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        SQLiteTaskRepository(self._path)
        self._initialize()
        path.chmod(0o600)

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
                CREATE TABLE IF NOT EXISTS tool_approvals (
                    approval_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    call_id TEXT NOT NULL,
                    arguments_digest TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    approved_at TEXT,
                    consumed_at TEXT,
                    UNIQUE(task_id, tool_name, call_id)
                );
                CREATE INDEX IF NOT EXISTS idx_tool_approvals_owner_status
                    ON tool_approvals(owner_id, status, created_at);
            """)

    def request(
        self,
        task_id: str,
        *,
        owner_id: str,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        ttl: timedelta = timedelta(minutes=10),
        now: datetime | None = None,
    ) -> ApprovalRecord:
        if not task_id.strip() or not owner_id.strip():
            raise ValueError("task_id and owner_id must not be empty")
        if not tool_name.strip() or not call_id.strip():
            raise ValueError("tool_name and call_id must not be empty")
        if ttl.total_seconds() <= 0:
            raise ValueError("approval ttl must be positive")
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = _arguments_digest(arguments)
        approval_id = str(uuid4())
        expires = current + ttl
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT task_id, status FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if task is None:
                raise ApprovalError("task not found for this owner")
            if task["status"] not in {"running", "waiting_for_approval"}:
                raise ApprovalError("task is not in a state that can request approval")
            existing = connection.execute(
                """SELECT * FROM tool_approvals
                   WHERE task_id = ? AND tool_name = ? AND call_id = ?""",
                (task_id, tool_name, call_id),
            ).fetchone()
            if existing is not None:
                if existing["arguments_digest"] != digest:
                    raise ApprovalConflict("tool call arguments changed after approval request")
                if existing["status"] in {
                    ApprovalStatus.PENDING.value, ApprovalStatus.APPROVED.value,
                }:
                    if current >= datetime.fromisoformat(existing["expires_at"]):
                        raise ApprovalConflict("this tool call approval has expired")
                    return self._to_record(existing)
                raise ApprovalConflict("this tool call already reached a terminal approval state")
            connection.execute(
                """INSERT INTO tool_approvals
                   (approval_id, task_id, owner_id, tool_name, call_id,
                    arguments_digest, status, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    approval_id, task_id, owner_id, tool_name, call_id, digest,
                    ApprovalStatus.PENDING.value, current.isoformat(), expires.isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM tool_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        return self._to_record(row)

    def get(self, approval_id: str, *, owner_id: str) -> ApprovalRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT a.*, t.status AS task_status
                   FROM tool_approvals a JOIN tasks t ON t.task_id = a.task_id
                   WHERE a.approval_id = ? AND a.owner_id = ?""",
                (approval_id, owner_id),
            ).fetchone()
        return self._to_record(row) if row else None

    def list_for_task(
        self, task_id: str, *, owner_id: str, include_terminal: bool = False
    ) -> tuple[ApprovalRecord, ...]:
        query = "SELECT * FROM tool_approvals WHERE task_id = ? AND owner_id = ?"
        params: tuple[object, ...] = (task_id, owner_id)
        if not include_terminal:
            query += " AND status IN (?, ?)"
            params += (ApprovalStatus.PENDING.value, ApprovalStatus.APPROVED.value)
        query += " ORDER BY created_at, approval_id"
        with self._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return tuple(self._to_record(row) for row in rows)

    @staticmethod
    def matches_call(
        record: ApprovalRecord,
        *,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
    ) -> bool:
        return (
            record.tool_name == tool_name
            and record.call_id == call_id
            and record.arguments_digest == _arguments_digest(arguments)
        )

    def approve(
        self,
        approval_id: str,
        *,
        owner_id: str,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        now: datetime | None = None,
    ) -> ApprovalRecord | None:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT a.*, t.status AS task_status
                   FROM tool_approvals a JOIN tasks t ON t.task_id = a.task_id
                   WHERE a.approval_id = ? AND a.owner_id = ?""",
                (approval_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            if (
                row["tool_name"] != tool_name
                or row["call_id"] != call_id
                or row["arguments_digest"] != _arguments_digest(arguments)
            ):
                raise ApprovalConflict("approval does not match the exact tool call and arguments")
            if row["status"] == ApprovalStatus.APPROVED.value:
                if current >= datetime.fromisoformat(row["expires_at"]):
                    connection.execute(
                        "UPDATE tool_approvals SET status = ? WHERE approval_id = ?",
                        (ApprovalStatus.EXPIRED.value, approval_id),
                    )
                    return None
                return self._to_record(row)
            if row["status"] != ApprovalStatus.PENDING.value:
                return None
            if row["task_status"] != "waiting_for_approval":
                return None
            if current >= datetime.fromisoformat(row["expires_at"]):
                connection.execute(
                    "UPDATE tool_approvals SET status = ? WHERE approval_id = ?",
                    (ApprovalStatus.EXPIRED.value, approval_id),
                )
                return None
            connection.execute(
                """UPDATE tool_approvals SET status = ?, approved_at = ?
                   WHERE approval_id = ? AND owner_id = ? AND status = ?""",
                (
                    ApprovalStatus.APPROVED.value, current.isoformat(),
                    approval_id, owner_id, ApprovalStatus.PENDING.value,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM tool_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        return self._to_record(updated)

    def reject(self, approval_id: str, *, owner_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE tool_approvals SET status = ?
                   WHERE approval_id = ? AND owner_id = ? AND status = ?""",
                (
                    ApprovalStatus.REJECTED.value, approval_id, owner_id,
                    ApprovalStatus.PENDING.value,
                ),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _transition_task_in_transaction(
        connection: sqlite3.Connection,
        task_id: str,
        owner_id: str,
        expected_version: int,
        target: TaskStatus,
        reason: str,
    ) -> TaskRecord:
        row = connection.execute(
            "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?",
            (task_id, owner_id),
        ).fetchone()
        if row is None:
            raise ApprovalError("task not found for this owner")
        events = connection.execute(
            """SELECT * FROM task_events WHERE task_id = ?
               ORDER BY occurred_at, event_id""",
            (task_id,),
        ).fetchall()
        current = SQLiteTaskRepository._to_record(row, events)
        updated = current.transition(
            target, expected_version=expected_version, reason=reason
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
            raise TaskVersionConflict("task changed during approval transition")
        SQLiteTaskRepository._insert_event(connection, updated.events[-1])
        return updated

    def approve_and_requeue(
        self,
        approval_id: str,
        *,
        task_id: str,
        owner_id: str,
        expected_task_version: int,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        now: datetime | None = None,
    ) -> tuple[ApprovalRecord, TaskRecord] | None:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = _arguments_digest(arguments)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT a.*, t.status AS task_status
                   FROM tool_approvals a JOIN tasks t ON t.task_id = a.task_id
                   WHERE a.approval_id = ? AND a.task_id = ? AND a.owner_id = ?""",
                (approval_id, task_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            if (
                row["tool_name"] != tool_name
                or row["call_id"] != call_id
                or row["arguments_digest"] != digest
            ):
                raise ApprovalConflict("approval does not match the exact tool call and arguments")
            if row["task_status"] != TaskStatus.WAITING_FOR_APPROVAL.value:
                raise ApprovalConflict("task is not waiting for approval")
            if row["status"] not in {
                ApprovalStatus.PENDING.value, ApprovalStatus.APPROVED.value,
            }:
                return None
            if current >= datetime.fromisoformat(row["expires_at"]):
                connection.execute(
                    "UPDATE tool_approvals SET status = ? WHERE approval_id = ?",
                    (ApprovalStatus.EXPIRED.value, approval_id),
                )
                return None
            if row["status"] == ApprovalStatus.PENDING.value:
                connection.execute(
                    """UPDATE tool_approvals SET status = ?, approved_at = ?
                       WHERE approval_id = ? AND status = ?""",
                    (
                        ApprovalStatus.APPROVED.value, current.isoformat(),
                        approval_id, ApprovalStatus.PENDING.value,
                    ),
                )
            updated_task = self._transition_task_in_transaction(
                connection, task_id, owner_id, expected_task_version,
                TaskStatus.QUEUED, "tool action approved; task requeued",
            )
            updated_approval = connection.execute(
                "SELECT * FROM tool_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        return self._to_record(updated_approval), updated_task

    def reject_and_cancel(
        self,
        approval_id: str,
        *,
        task_id: str,
        owner_id: str,
        expected_task_version: int,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
    ) -> tuple[ApprovalRecord, TaskRecord] | None:
        digest = _arguments_digest(arguments)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT a.*, t.status AS task_status
                   FROM tool_approvals a JOIN tasks t ON t.task_id = a.task_id
                   WHERE a.approval_id = ? AND a.task_id = ? AND a.owner_id = ?""",
                (approval_id, task_id, owner_id),
            ).fetchone()
            if row is None:
                return None
            if (
                row["tool_name"] != tool_name
                or row["call_id"] != call_id
                or row["arguments_digest"] != digest
            ):
                raise ApprovalConflict("approval does not match the exact tool call and arguments")
            if row["task_status"] != TaskStatus.WAITING_FOR_APPROVAL.value:
                raise ApprovalConflict("task is not waiting for approval")
            if row["status"] not in {
                ApprovalStatus.PENDING.value, ApprovalStatus.REJECTED.value,
            }:
                return None
            if row["status"] == ApprovalStatus.PENDING.value:
                connection.execute(
                    "UPDATE tool_approvals SET status = ? WHERE approval_id = ?",
                    (ApprovalStatus.REJECTED.value, approval_id),
                )
            updated_task = self._transition_task_in_transaction(
                connection, task_id, owner_id, expected_task_version,
                TaskStatus.CANCELLED, "task cancelled after tool action was rejected",
            )
            updated_approval = connection.execute(
                "SELECT * FROM tool_approvals WHERE approval_id = ?",
                (approval_id,),
            ).fetchone()
        return self._to_record(updated_approval), updated_task

    def cancel_task_and_revoke(
        self,
        task_id: str,
        *,
        owner_id: str,
        expected_task_version: int,
    ) -> TaskRecord:
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            updated_task = self._transition_task_in_transaction(
                connection, task_id, owner_id, expected_task_version,
                TaskStatus.CANCELLED, "cancelled by user",
            )
            connection.execute(
                """UPDATE tool_approvals SET status = ?
                   WHERE task_id = ? AND owner_id = ?
                     AND status IN (?, ?)""",
                (
                    ApprovalStatus.REJECTED.value,
                    task_id,
                    owner_id,
                    ApprovalStatus.PENDING.value,
                    ApprovalStatus.APPROVED.value,
                ),
            )
        return updated_task

    def revoke_for_task(self, task_id: str, *, owner_id: str) -> int:
        """Invalidate all unconsumed approvals after task cancellation."""
        with self._connection() as connection:
            cursor = connection.execute(
                """UPDATE tool_approvals SET status = ?
                   WHERE task_id = ? AND owner_id = ?
                     AND status IN (?, ?)""",
                (
                    ApprovalStatus.REJECTED.value,
                    task_id,
                    owner_id,
                    ApprovalStatus.PENDING.value,
                    ApprovalStatus.APPROVED.value,
                ),
            )
        return cursor.rowcount

    def consume(
        self,
        task_id: str,
        *,
        owner_id: str,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        now: datetime | None = None,
    ) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = _arguments_digest(arguments)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """SELECT a.approval_id, a.expires_at, t.status AS task_status
                   FROM tool_approvals a JOIN tasks t ON t.task_id = a.task_id
                   WHERE a.task_id = ? AND a.owner_id = ? AND a.tool_name = ?
                     AND a.call_id = ? AND a.arguments_digest = ? AND a.status = ?""",
                (
                    task_id, owner_id, tool_name, call_id, digest,
                    ApprovalStatus.APPROVED.value,
                ),
            ).fetchone()
            if row is None or row["task_status"] != "running":
                return False
            if current >= datetime.fromisoformat(row["expires_at"]):
                connection.execute(
                    "UPDATE tool_approvals SET status = ? WHERE approval_id = ?",
                    (ApprovalStatus.EXPIRED.value, row["approval_id"]),
                )
                return False
            cursor = connection.execute(
                """UPDATE tool_approvals SET status = ?, consumed_at = ?
                   WHERE approval_id = ? AND status = ?""",
                (
                    ApprovalStatus.CONSUMED.value, current.isoformat(),
                    row["approval_id"], ApprovalStatus.APPROVED.value,
                ),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _to_record(row: sqlite3.Row) -> ApprovalRecord:
        return ApprovalRecord(
            approval_id=row["approval_id"],
            task_id=row["task_id"],
            owner_id=row["owner_id"],
            tool_name=row["tool_name"],
            call_id=row["call_id"],
            arguments_digest=row["arguments_digest"],
            status=ApprovalStatus(row["status"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            approved_at=datetime.fromisoformat(row["approved_at"]) if row["approved_at"] else None,
            consumed_at=datetime.fromisoformat(row["consumed_at"]) if row["consumed_at"] else None,
        )

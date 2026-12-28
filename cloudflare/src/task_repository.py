"""Async D1 task repository for the Cloudflare Worker runtime.

D1 batch() is used for atomic multi-statement writes. SQLite repositories remain
the local development implementation; this adapter never opens local files.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from backend.app.tasks.state import (
    TaskEvent,
    TaskRecord,
    TaskStatus,
    TaskVersionConflict,
)
from .d1 import D1Database


class D1TaskRepository:
    def __init__(self, database: D1Database) -> None:
        self._db = database

    @staticmethod
    def _record(row: dict[str, Any], event_rows: list[dict[str, Any]]) -> TaskRecord:
        events = tuple(
            TaskEvent(
                event_id=str(item["event_id"]),
                task_id=str(item["task_id"]),
                from_status=TaskStatus(item["from_status"]) if item["from_status"] else None,
                to_status=TaskStatus(item["to_status"]),
                occurred_at=datetime.fromisoformat(str(item["occurred_at"])),
                reason=item.get("reason"),
            )
            for item in event_rows
        )
        return TaskRecord(
            task_id=str(row["task_id"]),
            title=str(row["title"]),
            data_class=str(row["data_class"]),
            status=TaskStatus(row["status"]),
            version=int(row["version"]),
            created_at=datetime.fromisoformat(str(row["created_at"])),
            updated_at=datetime.fromisoformat(str(row["updated_at"])),
            events=events,
        )

    @staticmethod
    def _event_params(event: TaskEvent) -> tuple[Any, ...]:
        return (
            event.event_id,
            event.task_id,
            event.from_status.value if event.from_status else None,
            event.to_status.value,
            event.occurred_at.isoformat(),
            event.reason,
        )

    async def _events(self, task_id: str) -> list[dict[str, Any]]:
        return await self._db.fetch_all(
            """SELECT event_id, task_id, from_status, to_status, occurred_at, reason
               FROM task_events WHERE task_id = ?
               ORDER BY occurred_at, event_id""",
            (task_id,),
        )

    async def create(
        self,
        title: str,
        *,
        owner_id: str,
        data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
    ) -> TaskRecord:
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        task = TaskRecord.create(title, data_class=data_class, initial_status=initial_status)
        await self._db.batch([
            (
                """INSERT INTO tasks
                   (task_id, owner_id, title, data_class, status, version, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    task.task_id, owner_id, task.title, task.data_class, task.status.value,
                    task.version, task.created_at.isoformat(), task.updated_at.isoformat(),
                ),
            ),
            (
                """INSERT INTO task_events
                   (event_id, task_id, from_status, to_status, occurred_at, reason)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                self._event_params(task.events[0]),
            ),
        ])
        return task

    async def get(self, task_id: str, *, owner_id: str) -> TaskRecord | None:
        row = await self._db.fetch_one(
            "SELECT * FROM tasks WHERE task_id = ? AND owner_id = ?",
            (task_id, owner_id),
        )
        if row is None:
            return None
        return self._record(row, await self._events(task_id))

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
        records = []
        for row in rows:
            records.append(self._record(row, await self._events(str(row["task_id"]))))
        return tuple(records)

    async def transition(
        self,
        task_id: str,
        target: TaskStatus,
        *,
        owner_id: str,
        expected_version: int,
        reason: str | None = None,
    ) -> TaskRecord | None:
        current = await self.get(task_id, owner_id=owner_id)
        if current is None:
            return None
        updated = current.transition(
            target, expected_version=expected_version, reason=reason
        )
        results = await self._db.batch([
            (
                """UPDATE tasks SET status = ?, version = ?, updated_at = ?
                   WHERE task_id = ? AND owner_id = ? AND version = ?""",
                (
                    updated.status.value, updated.version, updated.updated_at.isoformat(),
                    task_id, owner_id, expected_version,
                ),
            ),
            (
                """INSERT INTO task_events
                   (event_id, task_id, from_status, to_status, occurred_at, reason)
                   SELECT ?, ?, ?, ?, ?, ? FROM tasks
                   WHERE task_id = ? AND owner_id = ? AND version = ?""",
                self._event_params(updated.events[-1])
                + (task_id, owner_id, updated.version),
            ),
        ])
        changes = 0
        if results:
            first = results[0]
            if isinstance(first, dict):
                meta = first.get("meta") or {}
                changes = int(meta.get("changes", 0))
            else:
                meta = getattr(first, "meta", None)
                if meta is not None:
                    meta = meta.to_py() if callable(getattr(meta, "to_py", None)) else meta
                    changes = int(meta.get("changes", 0))
        if changes != 1:
            raise TaskVersionConflict("task changed during transition")
        if target in {
            TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED,
            TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE,
            TaskStatus.PAUSED,
        }:
            await self._db.execute("DELETE FROM task_leases WHERE task_id = ?", (task_id,))
        return updated

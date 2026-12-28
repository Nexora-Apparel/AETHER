"""Deterministic task lifecycle primitives with optimistic concurrency.

Persistence, scheduling, and distributed leases are intentionally separate
layers. This module contains no network, database, or paid-service dependency.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4


class TaskStatus(StrEnum):
    QUEUED = "queued"
    PLANNING = "planning"
    RUNNING = "running"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    WAITING_FOR_RESOURCE = "waiting_for_resource"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = frozenset({
    TaskStatus.SUCCEEDED,
    TaskStatus.FAILED,
    TaskStatus.CANCELLED,
})

_ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.QUEUED: frozenset({TaskStatus.PLANNING, TaskStatus.CANCELLED}),
    TaskStatus.PLANNING: frozenset({
        TaskStatus.RUNNING, TaskStatus.WAITING_FOR_APPROVAL,
        TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.FAILED, TaskStatus.CANCELLED,
    }),
    TaskStatus.RUNNING: frozenset({
        TaskStatus.WAITING_FOR_APPROVAL, TaskStatus.WAITING_FOR_RESOURCE,
        TaskStatus.PAUSED, TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED,
    }),
    TaskStatus.WAITING_FOR_APPROVAL: frozenset({
        TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.CANCELLED,
    }),
    TaskStatus.WAITING_FOR_RESOURCE: frozenset({
        TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.CANCELLED,
    }),
    TaskStatus.PAUSED: frozenset({
        TaskStatus.QUEUED, TaskStatus.PLANNING, TaskStatus.RUNNING, TaskStatus.CANCELLED,
    }),
    TaskStatus.SUCCEEDED: frozenset(),
    TaskStatus.FAILED: frozenset(),
    TaskStatus.CANCELLED: frozenset(),
}


class InvalidTaskTransition(ValueError):
    pass


class TaskVersionConflict(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class TaskEvent:
    event_id: str
    task_id: str
    from_status: TaskStatus | None
    to_status: TaskStatus
    occurred_at: datetime
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class TaskRecord:
    task_id: str
    title: str
    data_class: str = "confidential"
    status: TaskStatus = TaskStatus.QUEUED
    version: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    events: tuple[TaskEvent, ...] = ()

    @classmethod
    def create(
        cls,
        title: str,
        *,
        data_class: str = "confidential",
        initial_status: TaskStatus = TaskStatus.QUEUED,
    ) -> "TaskRecord":
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("task title must not be empty")
        if data_class not in {"public", "internal", "confidential"}:
            raise ValueError("task data_class must be public, internal, or confidential")
        if initial_status not in {TaskStatus.QUEUED, TaskStatus.PAUSED}:
            raise ValueError("tasks may only be created queued or paused")
        now = datetime.now(timezone.utc)
        task_id = str(uuid4())
        event = TaskEvent(
            event_id=str(uuid4()),
            task_id=task_id,
            from_status=None,
            to_status=initial_status,
            occurred_at=now,
            reason=(
                "task created"
                if initial_status is TaskStatus.QUEUED
                else "task created paused for encrypted input"
            ),
        )
        return cls(
            task_id=task_id,
            title=clean_title,
            data_class=data_class,
            status=initial_status,
            created_at=now,
            updated_at=now,
            events=(event,),
        )

    def transition(
        self,
        target: TaskStatus,
        *,
        expected_version: int,
        reason: str | None = None,
    ) -> "TaskRecord":
        if expected_version != self.version:
            raise TaskVersionConflict(
                f"expected version {expected_version}, current version is {self.version}"
            )
        if target not in _ALLOWED_TRANSITIONS[self.status]:
            raise InvalidTaskTransition(f"cannot transition task from {self.status} to {target}")
        now = datetime.now(timezone.utc)
        event = TaskEvent(
            event_id=str(uuid4()),
            task_id=self.task_id,
            from_status=self.status,
            to_status=target,
            occurred_at=now,
            reason=reason,
        )
        return TaskRecord(
            task_id=self.task_id,
            title=self.title,
            data_class=self.data_class,
            status=target,
            version=self.version + 1,
            created_at=self.created_at,
            updated_at=now,
            events=self.events + (event,),
        )

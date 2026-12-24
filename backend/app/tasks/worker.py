"""Bounded asynchronous worker for AETHER's local SQLite task queue.

The worker executes only an explicitly supplied trusted handler. It is not an
OS sandbox and must not be given arbitrary model-generated Python or shell.
Lease recovery is at-least-once; handlers must make external writes idempotent.
"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum

from backend.app.persistence.sqlite_tasks import (
    SQLiteTaskRepository,
    TaskLeaseClaim,
    TaskLeaseError,
)
from backend.app.tasks.state import TaskRecord, TaskStatus


class WorkerOutcome(StrEnum):
    IDLE = "idle"
    SUCCEEDED = "succeeded"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    WAITING_FOR_RESOURCE = "waiting_for_resource"
    FAILED = "failed"
    LEASE_LOST = "lease_lost"


@dataclass(frozen=True, slots=True)
class TaskExecutionContext:
    task: TaskRecord
    owner_id: str

    @property
    def task_id(self) -> str:
        return self.task.task_id

    @property
    def title(self) -> str:
        return self.task.title

    @property
    def status(self) -> TaskStatus:
        return self.task.status

    @property
    def version(self) -> int:
        return self.task.version


Handler = Callable[[TaskExecutionContext], Awaitable[TaskStatus]]


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    worker_id: str
    lease_ttl: timedelta = timedelta(minutes=2)
    heartbeat_interval: float = 20.0

    def __post_init__(self) -> None:
        if not self.worker_id.strip():
            raise ValueError("worker_id must not be empty")
        if self.lease_ttl.total_seconds() <= 0:
            raise ValueError("lease_ttl must be positive")
        if self.heartbeat_interval <= 0:
            raise ValueError("heartbeat_interval must be positive")
        if self.heartbeat_interval >= self.lease_ttl.total_seconds():
            raise ValueError("heartbeat_interval must be shorter than lease_ttl")


class TaskWorker:
    def __init__(
        self,
        repository: SQLiteTaskRepository,
        handler: Handler,
        config: WorkerConfig,
    ) -> None:
        self._repository = repository
        self._handler = handler
        self._config = config

    async def run_once(self) -> WorkerOutcome:
        claim = self._repository.claim_next(
            self._config.worker_id,
            lease_ttl=self._config.lease_ttl,
        )
        if claim is None:
            return WorkerOutcome.IDLE

        try:
            running = self._transition(claim, TaskStatus.RUNNING, "worker started task")
            if running is None:
                return WorkerOutcome.LEASE_LOST
            return await self._execute_claim(claim, running)
        except TaskLeaseError:
            return WorkerOutcome.LEASE_LOST
        finally:
            self._repository.release_claim(
                claim.task.task_id, claim.worker_id, claim.token
            )

    async def run_forever(
        self,
        stop_event: asyncio.Event,
        *,
        idle_poll_interval: float = 2.0,
    ) -> None:
        """Poll until stopped; cancellation propagates to the active handler."""
        if idle_poll_interval <= 0:
            raise ValueError("idle_poll_interval must be positive")
        while not stop_event.is_set():
            run_task = asyncio.create_task(self.run_once())
            stop_task = asyncio.create_task(stop_event.wait())
            done, _ = await asyncio.wait(
                {run_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
            )
            if stop_task in done:
                if not run_task.done():
                    run_task.cancel()
                await asyncio.gather(run_task, return_exceptions=True)
                return
            stop_task.cancel()
            await asyncio.gather(stop_task, return_exceptions=True)
            outcome = run_task.result()
            if outcome is WorkerOutcome.IDLE:
                try:
                    await asyncio.wait_for(
                        stop_event.wait(), timeout=idle_poll_interval
                    )
                except TimeoutError:
                    pass

    async def _execute_claim(
        self, claim: TaskLeaseClaim, running: TaskRecord
    ) -> WorkerOutcome:
        context = TaskExecutionContext(task=running, owner_id=claim.owner_id)
        work = asyncio.create_task(self._handler(context))
        heartbeat = asyncio.create_task(self._watch_lease(claim))
        try:
            done, _ = await asyncio.wait(
                {work, heartbeat}, return_when=asyncio.FIRST_COMPLETED
            )
            if heartbeat in done and not heartbeat.result():
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)
                return WorkerOutcome.LEASE_LOST

            heartbeat.cancel()
            await asyncio.gather(heartbeat, return_exceptions=True)
            target = work.result()
            allowed = {
                TaskStatus.SUCCEEDED: WorkerOutcome.SUCCEEDED,
                TaskStatus.WAITING_FOR_APPROVAL: WorkerOutcome.WAITING_FOR_APPROVAL,
                TaskStatus.WAITING_FOR_RESOURCE: WorkerOutcome.WAITING_FOR_RESOURCE,
            }
            if target not in allowed:
                raise ValueError("handler returned a non-terminal or unsupported task status")
            updated = self._transition(claim, target, "trusted task handler completed")
            return allowed[target] if updated is not None else WorkerOutcome.LEASE_LOST
        except asyncio.CancelledError:
            work.cancel()
            await asyncio.gather(work, return_exceptions=True)
            try:
                self._transition(claim, TaskStatus.PAUSED, "worker shutdown requested")
            except TaskLeaseError:
                pass
            raise
        except Exception:
            try:
                updated = self._transition(
                    claim, TaskStatus.FAILED, "task handler failed"
                )
            except (TaskLeaseError, RuntimeError):
                return WorkerOutcome.LEASE_LOST
            return WorkerOutcome.FAILED if updated is not None else WorkerOutcome.LEASE_LOST
        finally:
            if not heartbeat.done():
                heartbeat.cancel()
            if not work.done():
                work.cancel()
            await asyncio.gather(heartbeat, work, return_exceptions=True)

    async def _watch_lease(self, claim: TaskLeaseClaim) -> bool:
        while True:
            await asyncio.sleep(self._config.heartbeat_interval)
            renewed = self._repository.heartbeat(
                claim.task.task_id,
                claim.worker_id,
                claim.token,
                lease_ttl=self._config.lease_ttl,
            )
            if renewed is None:
                return False

    def _transition(
        self, claim: TaskLeaseClaim, target: TaskStatus, reason: str
    ) -> TaskRecord | None:
        current = self._repository.get(claim.task.task_id, owner_id=claim.owner_id)
        if current is None:
            return None
        return self._repository.transition_claimed(
            claim.task.task_id,
            target,
            owner_id=claim.owner_id,
            worker_id=claim.worker_id,
            token=claim.token,
            expected_version=current.version,
            reason=reason,
        )

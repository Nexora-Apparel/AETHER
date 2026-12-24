import asyncio
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import TaskWorker, WorkerConfig, WorkerOutcome


class TaskWorkerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.repository = SQLiteTaskRepository(Path(self.temp_dir.name) / "tasks.sqlite3")

    async def test_idle_when_queue_is_empty(self):
        async def handler(task):
            return TaskStatus.SUCCEEDED

        worker = TaskWorker(self.repository, handler, WorkerConfig("worker-a"))
        self.assertEqual(await worker.run_once(), WorkerOutcome.IDLE)

    async def test_executes_trusted_handler_and_persists_success(self):
        task = self.repository.create("build module", owner_id="owner-1")
        seen = []
        seen_owner = []

        async def handler(claimed_task):
            seen.append(claimed_task.task_id)
            seen_owner.append(claimed_task.owner_id)
            return TaskStatus.SUCCEEDED

        worker = TaskWorker(
            self.repository,
            handler,
            WorkerConfig("worker-a", heartbeat_interval=0.02, lease_ttl=timedelta(seconds=1)),
        )
        self.assertEqual(await worker.run_once(), WorkerOutcome.SUCCEEDED)
        saved = self.repository.get(task.task_id, owner_id="owner-1")
        self.assertEqual(seen, [task.task_id])
        self.assertEqual(seen_owner, ["owner-1"])
        self.assertEqual(saved.status, TaskStatus.SUCCEEDED)

    async def test_handler_failure_is_recorded(self):
        task = self.repository.create("failing task", owner_id="owner-1")

        async def handler(_):
            raise RuntimeError("simulated failure")

        worker = TaskWorker(self.repository, handler, WorkerConfig("worker-a"))
        self.assertEqual(await worker.run_once(), WorkerOutcome.FAILED)
        saved = self.repository.get(task.task_id, owner_id="owner-1")
        self.assertEqual(saved.status, TaskStatus.FAILED)

    async def test_lease_loss_cancels_running_handler(self):
        task = self.repository.create("long task", owner_id="owner-1")
        cancelled = asyncio.Event()
        original_heartbeat = self.repository.heartbeat

        def lose_lease(*args, **kwargs):
            return None

        async def handler(_):
            try:
                await asyncio.sleep(5)
                return TaskStatus.SUCCEEDED
            except asyncio.CancelledError:
                cancelled.set()
                raise

        self.repository.heartbeat = lose_lease
        worker = TaskWorker(
            self.repository,
            handler,
            WorkerConfig("worker-a", heartbeat_interval=0.01, lease_ttl=timedelta(seconds=1)),
        )
        outcome = await worker.run_once()
        self.repository.heartbeat = original_heartbeat
        self.assertEqual(outcome, WorkerOutcome.LEASE_LOST)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(
            self.repository.get(task.task_id, owner_id="owner-1").status,
            TaskStatus.RUNNING,
        )

    async def test_polling_loop_stops_after_handler_signals_stop(self):
        self.repository.create("one task", owner_id="owner-1")
        stop_event = asyncio.Event()
        executions = []

        async def handler(_):
            executions.append("ran")
            stop_event.set()
            return TaskStatus.SUCCEEDED

        worker = TaskWorker(
            self.repository,
            handler,
            WorkerConfig("worker-a", heartbeat_interval=0.02, lease_ttl=timedelta(seconds=1)),
        )
        await asyncio.wait_for(
            worker.run_forever(stop_event, idle_poll_interval=0.01),
            timeout=1,
        )
        self.assertEqual(executions, ["ran"])

    async def test_shutdown_cancels_active_handler_and_pauses_task(self):
        task = self.repository.create("long-running task", owner_id="owner-1")
        stop_event = asyncio.Event()
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def handler(_):
            started.set()
            try:
                await asyncio.sleep(5)
                return TaskStatus.SUCCEEDED
            except asyncio.CancelledError:
                cancelled.set()
                raise

        worker = TaskWorker(
            self.repository,
            handler,
            WorkerConfig("worker-a", heartbeat_interval=0.02, lease_ttl=timedelta(seconds=1)),
        )
        runner = asyncio.create_task(
            worker.run_forever(stop_event, idle_poll_interval=0.01)
        )
        await asyncio.wait_for(started.wait(), timeout=1)
        stop_event.set()
        await asyncio.wait_for(runner, timeout=1)
        saved = self.repository.get(task.task_id, owner_id="owner-1")
        self.assertTrue(cancelled.is_set())
        self.assertEqual(saved.status, TaskStatus.PAUSED)

    def test_worker_config_rejects_heartbeat_longer_than_lease(self):
        with self.assertRaisesRegex(ValueError, "shorter"):
            WorkerConfig("worker-a", lease_ttl=timedelta(seconds=1), heartbeat_interval=1)


if __name__ == "__main__":
    unittest.main()

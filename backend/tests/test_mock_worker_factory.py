import tempfile
import unittest
from pathlib import Path

from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.persistence.sqlite_checkpoints import SQLiteCheckpointRepository
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.factory import build_mock_worker, build_openrouter_worker
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import WorkerOutcome


class MockWorkerFactoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_openrouter_worker_factory_composes_without_network_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "openrouter.sqlite3"
            worker = build_openrouter_worker(
                database,
                bytes(range(32)),
                "test-openrouter-key",
            )
            self.assertIsNotNone(worker)

    async def test_factory_runs_fully_local_mock_agent_and_saves_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "mock.sqlite3"
            key = bytes(range(32))
            tasks = SQLiteTaskRepository(database)
            task = tasks.create("Summarize this task", owner_id="owner-1")
            worker = build_mock_worker(
                database,
                key,
                worker_id="test-mock-worker",
                mock_response="Deterministic local result.",
            )
            outcome = await worker.run_once()
            saved = tasks.get(task.task_id, owner_id="owner-1")
            checkpoints = AgentCheckpointStore(
                SQLiteCheckpointRepository(database, key)
            )
            checkpoint = checkpoints.load(task.task_id, owner_id="owner-1")
            self.assertEqual(outcome, WorkerOutcome.SUCCEEDED)
            self.assertEqual(saved.status, TaskStatus.SUCCEEDED)
            self.assertEqual(
                checkpoint.messages[-1].content[0].text,
                "Deterministic local result.",
            )


if __name__ == "__main__":
    unittest.main()

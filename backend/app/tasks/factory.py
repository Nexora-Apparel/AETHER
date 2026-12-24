"""Zero-cost local worker factories for development and integration tests."""
from __future__ import annotations

from pathlib import Path

from backend.app.models.mock_provider import MockModelProvider
from backend.app.orchestration.agent_loop import ModelAgentLoop
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.persistence.sqlite_approvals import SQLiteApprovalRepository
from backend.app.persistence.sqlite_checkpoints import SQLiteCheckpointRepository
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.tasks.agent_handler import AgentTaskHandler
from backend.app.tasks.worker import TaskWorker, WorkerConfig
from backend.app.tools.registry import ModelToolRegistry


def build_mock_worker(
    database_path: str | Path,
    checkpoint_key: bytes,
    *,
    worker_id: str = "local-mock-worker",
    mock_response: str = "AETHER mock response",
) -> TaskWorker:
    """Build a fully local smoke-test worker; this is not real model inference."""
    tasks = SQLiteTaskRepository(database_path)
    approvals = SQLiteApprovalRepository(database_path)
    checkpoints = AgentCheckpointStore(
        SQLiteCheckpointRepository(database_path, checkpoint_key)
    )
    operations = SQLiteToolOperationRepository(database_path, checkpoint_key)
    tools = ModelToolRegistry(operation_repository=operations)
    provider = MockModelProvider(response_text=mock_response)
    loop = ModelAgentLoop(
        provider,
        tools,
        model="aether-deterministic-mock",
        approval_repository=approvals,
        operation_repository=operations,
    )
    handler = AgentTaskHandler(
        loop,
        checkpoints,
        model="aether-deterministic-mock",
    )
    return TaskWorker(tasks, handler, WorkerConfig(worker_id=worker_id))

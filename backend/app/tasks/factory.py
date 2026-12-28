"""Zero-cost local worker factories for development and integration tests."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from backend.app.models.contracts import ModelProvider
from backend.app.models.openrouter import build_openrouter_free_router

from backend.app.models.mock_provider import MockModelProvider
from backend.app.orchestration.agent_loop import ModelAgentLoop
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.persistence.sqlite_approvals import SQLiteApprovalRepository
from backend.app.persistence.sqlite_checkpoints import SQLiteCheckpointRepository
from backend.app.persistence.sqlite_memory import SQLiteMemoryRepository
from backend.app.persistence.sqlite_quota import SQLiteQuotaLedger
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.persistence.sqlite_task_inputs import SQLiteTaskInputRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.tasks.agent_handler import AgentTaskHandler
from backend.app.tasks.worker import TaskWorker, WorkerConfig
from backend.app.tools.builtin import register_builtin_tools
from backend.app.tools.registry import ModelToolRegistry
from backend.app.tools.wikipedia import register_public_research_tool


def build_agent_worker(
    database_path: str | Path,
    checkpoint_key: bytes,
    *,
    provider: ModelProvider,
    model: str,
    worker_id: str = "local-agent-worker",
    register_tools: Callable[[ModelToolRegistry], None] | None = None,
    allow_free_fallback: bool = False,
) -> TaskWorker:
    """Compose a bounded agent worker around an explicitly supplied provider.

    Provider credentials and network configuration remain the caller's
    responsibility. The factory itself never selects a paid model or makes
    provider requests during construction.
    """
    if not model.strip():
        raise ValueError("model must not be empty")
    tasks = SQLiteTaskRepository(database_path)
    approvals = SQLiteApprovalRepository(database_path)
    checkpoints = AgentCheckpointStore(
        SQLiteCheckpointRepository(database_path, checkpoint_key)
    )
    memory = SQLiteMemoryRepository(database_path, checkpoint_key)
    task_inputs = SQLiteTaskInputRepository(database_path, checkpoint_key)
    operations = SQLiteToolOperationRepository(database_path, checkpoint_key)
    tools = ModelToolRegistry(operation_repository=operations)
    register_builtin_tools(tools)
    if register_tools is not None:
        register_tools(tools)
    loop = ModelAgentLoop(
        provider,
        tools,
        model=model,
        approval_repository=approvals,
        operation_repository=operations,
        allow_free_fallback=allow_free_fallback,
    )
    handler = AgentTaskHandler(
        loop, checkpoints, model=model, memory_repository=memory,
        task_input_repository=task_inputs,
    )
    return TaskWorker(tasks, handler, WorkerConfig(worker_id=worker_id))


def build_mock_worker(
    database_path: str | Path,
    checkpoint_key: bytes,
    *,
    worker_id: str = "local-mock-worker",
    mock_response: str = "AETHER mock response",
) -> TaskWorker:
    """Build a fully local smoke-test worker; this is not real model inference."""
    model = "aether-deterministic-mock"
    return build_agent_worker(
        database_path,
        checkpoint_key,
        provider=MockModelProvider(response_text=mock_response),
        model=model,
        worker_id=worker_id,
    )



def build_openrouter_worker(
    database_path: str | Path,
    checkpoint_key: bytes,
    api_key: str,
    *,
    model_id: str = "z-ai/glm-5.3:free",
    worker_id: str = "openrouter-free-worker",
    register_tools: Callable[[ModelToolRegistry], None] | None = None,
) -> TaskWorker:
    """Compose the optional public-data-only OpenRouter free inference worker."""
    quota_ledger = SQLiteQuotaLedger(database_path)
    provider = build_openrouter_free_router(
        api_key, model_id=model_id, quota_ledger=quota_ledger
    )

    def register_openrouter_tools(registry: ModelToolRegistry) -> None:
        register_public_research_tool(registry)
        if register_tools is not None:
            register_tools(registry)

    return build_agent_worker(
        database_path,
        checkpoint_key,
        provider=provider,
        model=model_id,
        worker_id=worker_id,
        register_tools=register_openrouter_tools,
        allow_free_fallback=True,
    )

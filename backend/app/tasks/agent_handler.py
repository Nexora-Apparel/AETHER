"""Worker adapter that runs the bounded model loop and persists encrypted state."""
from __future__ import annotations

from collections.abc import Callable

from backend.app.models.contracts import MessageRole, ModelMessage, TextPart
from backend.app.orchestration.agent_loop import AgentRunStatus, ModelAgentLoop
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import TaskExecutionContext
from backend.app.tools.policy import AuthorizationContext


AuthorizationFactory = Callable[[TaskExecutionContext], AuthorizationContext]


class AgentTaskHandler:
    """Connect task execution to model orchestration and encrypted checkpoints.

    The loop, approval repository, and operation ledger must share the same
    SQLite database. The checkpoint store encrypts conversation state; the
    loop's checkpoint callback persists before provider calls, before pending
    approvals, and after tool results, then this adapter saves the final state.
    """

    def __init__(
        self,
        loop: ModelAgentLoop,
        checkpoints: AgentCheckpointStore,
        *,
        model: str,
        authorization_factory: AuthorizationFactory | None = None,
        system_prompt: str = (
            "You are AETHER, a careful autonomous assistant. Use registered tools "
            "only when they are relevant. Never claim an action succeeded unless "
            "the tool result confirms it. Stop for approval when required."
        ),
    ) -> None:
        if not model.strip():
            raise ValueError("model must not be empty")
        if not system_prompt.strip():
            raise ValueError("system_prompt must not be empty")
        if loop.model != model:
            raise ValueError("handler model must match the model agent loop")
        self._loop = loop
        self._checkpoints = checkpoints
        self._model = model
        self._authorization_factory = authorization_factory
        self._system_prompt = system_prompt

    async def __call__(self, context: TaskExecutionContext) -> TaskStatus:
        checkpoint = self._checkpoints.load(
            context.task_id, owner_id=context.owner_id
        )
        authorization = (
            self._authorization_factory(context)
            if self._authorization_factory is not None
            else AuthorizationContext()
        )
        expected_version = checkpoint.version if checkpoint is not None else 0

        async def persist_checkpoint(messages, provider_state, pending_tool_call_id):
            nonlocal expected_version
            saved = self._checkpoints.save(
                context.task_id,
                owner_id=context.owner_id,
                model=self._model,
                messages=messages,
                expected_version=expected_version,
                provider_state=provider_state,
                pending_tool_call_id=pending_tool_call_id,
            )
            expected_version = saved.version

        if checkpoint is None:
            messages = (
                ModelMessage(
                    MessageRole.SYSTEM, (TextPart(self._system_prompt),)
                ),
                ModelMessage(
                    MessageRole.USER, (TextPart(context.title),)
                ),
            )
            result = await self._loop.run(
                messages,
                authorization=authorization,
                task_id=context.task_id,
                owner_id=context.owner_id,
                data_class=context.task.data_class,
                checkpoint_callback=persist_checkpoint,
            )
        elif checkpoint.model != self._model:
            raise ValueError("checkpoint model does not match the configured agent model")
        elif checkpoint.pending_tool_call_id is not None:
            result = await self._loop.resume_after_approval(
                checkpoint.messages,
                pending_tool_call_id=checkpoint.pending_tool_call_id,
                authorization=authorization,
                task_id=context.task_id,
                owner_id=context.owner_id,
                data_class=context.task.data_class,
                provider_state=checkpoint.provider_state,
                checkpoint_callback=persist_checkpoint,
            )
        else:
            result = await self._loop.run(
                checkpoint.messages,
                authorization=authorization,
                task_id=context.task_id,
                owner_id=context.owner_id,
                data_class=context.task.data_class,
                provider_state=checkpoint.provider_state,
                checkpoint_callback=persist_checkpoint,
            )

        pending_call_id = None
        if (
            result.status is AgentRunStatus.APPROVAL_REQUIRED
            and result.pending_tool is not None
            and result.approval_id is not None
        ):
            pending_call_id = result.pending_tool.call_id
        elif (
            result.status is AgentRunStatus.RECONCILIATION_REQUIRED
            and result.pending_tool is not None
        ):
            pending_call_id = result.pending_tool.call_id
        self._checkpoints.save(
            context.task_id,
            owner_id=context.owner_id,
            model=self._model,
            messages=result.messages,
            expected_version=expected_version,
            provider_state=result.provider_state,
            pending_tool_call_id=pending_call_id,
        )

        if result.status is AgentRunStatus.COMPLETED:
            return TaskStatus.SUCCEEDED
        if result.status is AgentRunStatus.APPROVAL_REQUIRED:
            if result.approval_id is None:
                # Never leave a task waiting for an approval record that does not exist.
                return TaskStatus.FAILED
            return TaskStatus.WAITING_FOR_APPROVAL
        if result.status in {
            AgentRunStatus.PROVIDER_ERROR,
            AgentRunStatus.RECONCILIATION_REQUIRED,
        }:
            return TaskStatus.WAITING_FOR_RESOURCE
        if result.status in {
            AgentRunStatus.TOOL_LIMIT_REACHED,
            AgentRunStatus.TURN_LIMIT_REACHED,
        }:
            return TaskStatus.PAUSED
        return TaskStatus.FAILED

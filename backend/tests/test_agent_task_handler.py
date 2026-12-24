import tempfile
import unittest
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCall,
)
from backend.app.orchestration.agent_loop import ModelAgentLoop
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.persistence.sqlite_approvals import ApprovalStatus, SQLiteApprovalRepository
from backend.app.persistence.sqlite_checkpoints import SQLiteCheckpointRepository
from backend.app.persistence.sqlite_memory import (
    MemoryKind, MemorySensitivity, SQLiteMemoryRepository,
)
from backend.app.persistence.sqlite_task_inputs import SQLiteTaskInputRepository
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.tasks.agent_handler import AgentTaskHandler
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import TaskExecutionContext
from backend.app.tools.policy import AuthorizationContext, ToolRisk, ToolSpec
from backend.app.tools.registry import ModelToolRegistry, ToolExecutionContext


class PublishArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str


class ScriptedProvider:
    provider_name = "scripted"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    async def health_check(self):
        return True

    async def generate(self, request):
        self.requests.append(request)
        next_response = self.responses.pop(0)
        if isinstance(next_response, Exception):
            raise next_response
        return next_response


def final_response(text):
    return ModelResponse(
        provider="scripted",
        model="test-model",
        response_id="final",
        message=ModelMessage(MessageRole.ASSISTANT, (TextPart(text),)),
        finish_reason=FinishReason.STOP,
    )


def tool_response(call):
    return ModelResponse(
        provider="scripted",
        model="test-model",
        response_id="tool",
        message=ModelMessage(MessageRole.ASSISTANT, ()),
        tool_calls=(call,),
        finish_reason=FinishReason.TOOL_CALLS,
    )


class AgentTaskHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "agent.sqlite3"
        self.tasks = SQLiteTaskRepository(self.database)
        self.task = self.tasks.create("Summarize the project", owner_id="owner-1")
        self.task = self.tasks.transition(
            self.task.task_id, TaskStatus.PLANNING,
            owner_id="owner-1", expected_version=0,
        )
        self.task = self.tasks.transition(
            self.task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=1,
        )
        self.approvals = SQLiteApprovalRepository(self.database)
        self.operations = SQLiteToolOperationRepository(self.database, b"o" * 32)
        self.checkpoints = AgentCheckpointStore(
            SQLiteCheckpointRepository(self.database, b"c" * 32)
        )

    async def test_missing_encrypted_instruction_never_falls_back_to_short_title(self):
        task = self.tasks.create(
            "Short metadata title",
            owner_id="owner-1",
            data_class="public",
            initial_status=TaskStatus.PAUSED,
        )
        task = self.tasks.transition(
            task.task_id, TaskStatus.QUEUED,
            owner_id="owner-1", expected_version=0,
        )
        task = self.tasks.transition(
            task.task_id, TaskStatus.PLANNING,
            owner_id="owner-1", expected_version=1,
        )
        task = self.tasks.transition(
            task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=2,
        )
        inputs = SQLiteTaskInputRepository(self.database, b"i" * 32)
        provider = ScriptedProvider(final_response("Should never run."))
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        handler = AgentTaskHandler(
            loop, self.checkpoints, model="test-model",
            task_input_repository=inputs,
        )
        with self.assertRaisesRegex(ValueError, "encrypted task instruction is missing"):
            await handler(TaskExecutionContext(task, "owner-1"))
        self.assertEqual(provider.requests, [])

    async def test_handler_uses_encrypted_long_form_task_instruction(self):
        task = self.tasks.create(
            "Short task title", owner_id="owner-1", data_class="public"
        )
        inputs = SQLiteTaskInputRepository(self.database, b"i" * 32)
        instruction = "Compare three public sources and explain conflicting evidence."
        inputs.save(task.task_id, instruction, owner_id="owner-1")
        task = self.tasks.transition(
            task.task_id, TaskStatus.PLANNING,
            owner_id="owner-1", expected_version=0,
        )
        task = self.tasks.transition(
            task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=1,
        )
        provider = ScriptedProvider(final_response("Research completed."))
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        handler = AgentTaskHandler(
            loop, self.checkpoints, model="test-model",
            task_input_repository=inputs,
        )
        outcome = await handler(TaskExecutionContext(task, "owner-1"))
        self.assertEqual(outcome, TaskStatus.SUCCEEDED)
        user_message = provider.requests[0].messages[-1]
        self.assertEqual(user_message.content[0].text, instruction)
        self.assertNotIn("Short task title", user_message.content[0].text)

    async def test_handler_runs_agent_and_persists_encrypted_checkpoint(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        provider = ScriptedProvider(final_response("Project summary ready."))
        loop = ModelAgentLoop(
            provider, registry, model="test-model",
            approval_repository=self.approvals,
        )
        handler = AgentTaskHandler(loop, self.checkpoints, model="test-model")
        context = TaskExecutionContext(self.task, "owner-1")
        outcome = await handler(context)
        saved = self.checkpoints.load(self.task.task_id, owner_id="owner-1")
        self.assertEqual(outcome, TaskStatus.SUCCEEDED)
        self.assertEqual(saved.messages[-1].content[0].text, "Project summary ready.")
        self.assertIsNone(saved.pending_tool_call_id)

    async def test_handler_injects_only_consented_memory_allowed_by_task_class(self):
        public_task = self.tasks.create(
            "Prepare a public project summary",
            owner_id="owner-1",
            data_class="public",
        )
        public_task = self.tasks.transition(
            public_task.task_id, TaskStatus.PLANNING,
            owner_id="owner-1", expected_version=0,
        )
        public_task = self.tasks.transition(
            public_task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=1,
        )
        memory = SQLiteMemoryRepository(self.database, b"m" * 32)
        memory.create(
            owner_id="owner-1",
            kind=MemoryKind.SEMANTIC,
            sensitivity=MemorySensitivity.PUBLIC,
            title="Public style preference",
            content="Use short headings.",
            source="user-approved",
            provenance="Explicit user entry",
            share_with_model=True,
        )
        memory.create(
            owner_id="owner-1",
            kind=MemoryKind.SEMANTIC,
            sensitivity=MemorySensitivity.CONFIDENTIAL,
            title="Private detail",
            content="NEVER_SEND_PRIVATE_DETAIL",
            source="user-approved",
            provenance="Explicit user entry",
            share_with_model=True,
        )
        memory.create(
            owner_id="owner-1",
            kind=MemoryKind.SEMANTIC,
            sensitivity=MemorySensitivity.PUBLIC,
            title="Local-only detail",
            content="NEVER_SEND_LOCAL_ONLY",
            source="user-approved",
            provenance="Explicit user entry",
            share_with_model=False,
        )
        provider = ScriptedProvider(final_response("Public summary."))
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        handler = AgentTaskHandler(
            loop, self.checkpoints, model="test-model", memory_repository=memory
        )
        outcome = await handler(TaskExecutionContext(public_task, "owner-1"))
        self.assertEqual(outcome, TaskStatus.SUCCEEDED)
        user_message = provider.requests[0].messages[-1]
        context_text = "".join(part.text for part in user_message.content if isinstance(part, TextPart))
        self.assertIn("Use short headings.", context_text)
        self.assertNotIn("NEVER_SEND_PRIVATE_DETAIL", context_text)
        self.assertNotIn("NEVER_SEND_LOCAL_ONLY", context_text)
        self.assertIn("Current task:", context_text)

    async def test_handler_passes_public_task_classification_to_provider(self):
        public_task = self.tasks.create(
            "Summarize public documentation",
            owner_id="owner-1",
            data_class="public",
        )
        public_task = self.tasks.transition(
            public_task.task_id, TaskStatus.PLANNING,
            owner_id="owner-1", expected_version=0,
        )
        public_task = self.tasks.transition(
            public_task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=1,
        )
        provider = ScriptedProvider(final_response("Public summary."))
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        handler = AgentTaskHandler(loop, self.checkpoints, model="test-model")
        outcome = await handler(TaskExecutionContext(public_task, "owner-1"))
        self.assertEqual(outcome, TaskStatus.SUCCEEDED)
        self.assertEqual(provider.requests[0].data_class, "public")

    async def test_handler_persists_pending_approval_then_resumes_after_approval(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        executed = []

        async def publish(arguments: PublishArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.content)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=PublishArguments,
            handler=publish,
            accepts_context=True,
        )
        provider = ScriptedProvider(
            tool_response(ToolCall("approval-call", "publish", {"content": "draft"})),
            final_response("Published successfully."),
        )
        loop = ModelAgentLoop(
            provider, registry, model="test-model",
            approval_repository=self.approvals,
        )
        handler = AgentTaskHandler(loop, self.checkpoints, model="test-model")
        context = TaskExecutionContext(self.task, "owner-1")

        first = await handler(context)
        checkpoint = self.checkpoints.load(self.task.task_id, owner_id="owner-1")
        approvals = self.approvals.list_for_task(self.task.task_id, owner_id="owner-1")
        self.assertEqual(first, TaskStatus.WAITING_FOR_APPROVAL)
        self.assertEqual(checkpoint.pending_tool_call_id, "approval-call")
        self.assertEqual(len(approvals), 1)
        self.assertEqual(approvals[0].status, ApprovalStatus.PENDING)

        waiting = self.tasks.transition(
            self.task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
            owner_id="owner-1", expected_version=self.task.version,
        )
        approved = self.approvals.approve(
            approvals[0].approval_id,
            owner_id="owner-1",
            tool_name="publish",
            call_id="approval-call",
            arguments={"content": "draft"},
        )
        self.assertEqual(approved.status, ApprovalStatus.APPROVED)
        running = self.tasks.transition(
            self.task.task_id, TaskStatus.RUNNING,
            owner_id="owner-1", expected_version=waiting.version,
        )

        second = await handler(TaskExecutionContext(running, "owner-1"))
        updated = self.checkpoints.load(self.task.task_id, owner_id="owner-1")
        self.assertEqual(second, TaskStatus.SUCCEEDED)
        self.assertIsNone(updated.pending_tool_call_id)
        self.assertEqual(executed, ["draft"])
        self.assertEqual(
            self.approvals.get(approvals[0].approval_id, owner_id="owner-1").status,
            ApprovalStatus.CONSUMED,
        )

    async def test_handler_rejects_checkpoint_from_different_model(self):
        self.checkpoints.save(
            self.task.task_id,
            owner_id="owner-1",
            model="other-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
        )
        loop = ModelAgentLoop(ScriptedProvider(), ModelToolRegistry(), model="test-model")
        handler = AgentTaskHandler(loop, self.checkpoints, model="test-model")
        with self.assertRaisesRegex(ValueError, "checkpoint model"):
            await handler(TaskExecutionContext(self.task, "owner-1"))


if __name__ == "__main__":
    unittest.main()

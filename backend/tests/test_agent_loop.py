import unittest

from pathlib import Path
import tempfile
from datetime import timedelta

from pydantic import BaseModel, ConfigDict

from backend.app.models.contracts import (
    FinishReason,
    MessageRole,
    ModelMessage,
    ModelProviderError,
    ModelResponse,
    ProviderErrorKind,
    TextPart,
    TokenUsage,
    ToolCall,
)
from backend.app.orchestration.agent_loop import AgentRunStatus, ModelAgentLoop
from backend.app.persistence.sqlite_approvals import ApprovalConflict, ApprovalStatus, SQLiteApprovalRepository
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.state import TaskStatus
from backend.app.tools.policy import AuthorizationContext, ToolRisk, ToolSpec
from backend.app.tools.registry import ModelToolRegistry, ToolExecutionContext


class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class ScriptedProvider:
    provider_name = "scripted"

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    async def health_check(self):
        return True

    async def generate(self, request):
        self.requests.append(request)
        next_item = self.responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def tool_response(*calls):
    return ModelResponse(
        provider="scripted",
        model="test-model",
        response_id="tool-turn",
        message=ModelMessage(MessageRole.ASSISTANT, ()),
        tool_calls=tuple(calls),
        finish_reason=FinishReason.TOOL_CALLS,
    )


def final_response(text):
    return ModelResponse(
        provider="scripted",
        model="test-model",
        response_id="final-turn",
        message=ModelMessage(MessageRole.ASSISTANT, (TextPart(text),)),
        finish_reason=FinishReason.STOP,
        usage=TokenUsage(input_tokens=10, output_tokens=4),
    )


class ModelAgentLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "agent-loop.sqlite3"
        self.task = SQLiteTaskRepository(self.database).create(
            "agent loop test task", owner_id="owner-1"
        )
        self.operations = SQLiteToolOperationRepository(self.database, b"l" * 32)

    def make_registry(self):
        return ModelToolRegistry(operation_repository=self.operations)

    async def test_executes_read_only_tool_and_preserves_conversation_protocol(self):
        registry = self.make_registry()
        calls = []

        async def search(arguments: SearchArguments) -> str:
            calls.append(arguments.query)
            return "two useful sources"

        registry.register(
            spec=ToolSpec("search", "Search public information", ToolRisk.READ_ONLY),
            arguments_model=SearchArguments,
            handler=search,
        )
        provider = ScriptedProvider(
            tool_response(ToolCall("call-1", "search", {"query": "AETHER"})),
            final_response("Research complete."),
        )
        loop = ModelAgentLoop(provider, registry, model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("Research AETHER"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.COMPLETED)
        self.assertEqual(result.final_text, "Research complete.")
        self.assertEqual(calls, ["AETHER"])
        self.assertEqual(result.model_calls, 2)
        self.assertEqual(result.tool_calls, 1)
        follow_up = provider.requests[1].messages
        self.assertEqual(follow_up[-2].tool_calls[0].call_id, "call-1")
        self.assertEqual(follow_up[-1].role, MessageRole.TOOL)
        self.assertEqual(follow_up[-1].tool_call_id, "call-1")

    async def test_explicit_free_fallback_setting_is_forwarded_to_model_provider(self):
        registry = self.make_registry()
        provider = ScriptedProvider(final_response("Fallback-ready response."))
        loop = ModelAgentLoop(
            provider, registry, model="test-model", allow_free_fallback=True
        )
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("test"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.COMPLETED)
        self.assertTrue(provider.requests[0].allow_free_fallback)

    async def test_side_effect_pauses_for_approval_without_running_handler(self):
        registry = self.make_registry()
        executed = []

        async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.query)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=SearchArguments,
            handler=publish,
            accepts_context=True,
        )
        provider = ScriptedProvider(
            tool_response(ToolCall("call-2", "publish", {"query": "draft"}))
        )
        loop = ModelAgentLoop(provider, registry, model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("Publish this"),)),),
            authorization=AuthorizationContext(),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, AgentRunStatus.APPROVAL_REQUIRED)
        self.assertEqual(result.pending_tool.call_id, "call-2")
        self.assertEqual(executed, [])
        self.assertEqual(result.model_calls, 1)

    async def test_approval_is_consumed_after_one_model_tool_call(self):
        registry = self.make_registry()
        executed = []

        async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.query)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=SearchArguments,
            handler=publish,
            accepts_context=True,
        )
        provider = ScriptedProvider(
            tool_response(
                ToolCall("approved-call", "publish", {"query": "first"}),
                ToolCall("unapproved-call", "publish", {"query": "second"}),
            )
        )
        loop = ModelAgentLoop(provider, registry, model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("Publish two items"),)),),
            authorization=AuthorizationContext(
                approved_tool_calls=frozenset({("publish", "approved-call")})
            ),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, AgentRunStatus.APPROVAL_REQUIRED)
        self.assertEqual(result.pending_tool.call_id, "unapproved-call")
        self.assertEqual(executed, ["first"])

    async def test_tool_output_truncation_uses_real_newline(self):
        registry = self.make_registry()

        async def search(arguments: SearchArguments) -> str:
            return "123456"

        registry.register(
            spec=ToolSpec("search", "Search", ToolRisk.READ_ONLY),
            arguments_model=SearchArguments,
            handler=search,
        )
        provider = ScriptedProvider(
            tool_response(ToolCall("truncate-call", "search", {"query": "x"})),
            final_response("done"),
        )
        loop = ModelAgentLoop(
            provider, registry, model="test-model", max_tool_result_chars=4
        )
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("search"),)),),
            authorization=AuthorizationContext(),
        )
        tool_result = next(
            message for message in result.messages if message.role is MessageRole.TOOL
        )
        self.assertEqual(
            tool_result.content[0].text,
            "1234\n[tool output truncated]",
        )

    async def test_checkpoint_callback_persists_pending_call_before_tool_execution(self):
        registry = self.make_registry()
        executed = []
        checkpoints = []

        async def search(arguments: SearchArguments) -> str:
            executed.append(arguments.query)
            return "found"

        registry.register(
            spec=ToolSpec("search", "Search", ToolRisk.READ_ONLY),
            arguments_model=SearchArguments,
            handler=search,
        )
        provider = ScriptedProvider(
            tool_response(ToolCall("checkpoint-call", "search", {"query": "AETHER"})),
            final_response("Found it."),
        )

        async def checkpoint_callback(messages, provider_state, pending_call_id):
            checkpoints.append((messages, pending_call_id, tuple(executed)))

        loop = ModelAgentLoop(provider, registry, model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("Search AETHER"),)),),
            authorization=AuthorizationContext(),
            checkpoint_callback=checkpoint_callback,
        )
        self.assertEqual(result.status, AgentRunStatus.COMPLETED)
        before_tool = next(item for item in checkpoints if item[1] == "checkpoint-call")
        self.assertEqual(before_tool[2], ())
        after_tool = next(
            item for item in checkpoints
            if item[1] is None and item[0][-1].role is MessageRole.TOOL
        )
        self.assertEqual(after_tool[2], ("AETHER",))

    async def test_pending_tool_call_resumes_after_exact_approval(self):
        registry = self.make_registry()
        executed = []

        async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.query)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=SearchArguments,
            handler=publish,
            accepts_context=True,
        )
        provider = ScriptedProvider(final_response("Publication confirmed."))
        loop = ModelAgentLoop(provider, registry, model="test-model")
        history = (
            ModelMessage(MessageRole.USER, (TextPart("Publish this"),)),
            ModelMessage(
                MessageRole.ASSISTANT,
                (),
                tool_calls=(ToolCall("call-approve", "publish", {"query": "draft"}),),
            ),
        )
        result = await loop.resume_after_approval(
            history,
            pending_tool_call_id="call-approve",
            authorization=AuthorizationContext(
                approved_tool_calls=frozenset({("publish", "call-approve")})
            ),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, AgentRunStatus.COMPLETED)
        self.assertEqual(executed, ["draft"])
        self.assertEqual(provider.requests[0].messages[-1].tool_call_id, "call-approve")

    async def test_consumed_side_effect_approval_is_not_replayed_after_checkpoint_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "recovery.sqlite3"
            tasks = SQLiteTaskRepository(database)
            task = tasks.create("side effect task", owner_id="owner-1")
            task = tasks.transition(
                task.task_id, TaskStatus.PLANNING,
                owner_id="owner-1", expected_version=0,
            )
            task = tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=1,
            )
            approvals = SQLiteApprovalRepository(database)
            operations = SQLiteToolOperationRepository(database, b"o" * 32)
            registry = ModelToolRegistry(operation_repository=operations)
            executed = []

            async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
                executed.append(arguments.query)
                return "published"

            registry.register(
                spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
                arguments_model=SearchArguments,
                handler=publish,
            accepts_context=True,
            )
            provider = ScriptedProvider(
                tool_response(ToolCall("crash-call", "publish", {"query": "draft"})),
                final_response("done"),
            )
            loop = ModelAgentLoop(
                provider, registry, model="test-model",
                approval_repository=approvals,
            )
            first = await loop.run(
                (ModelMessage(MessageRole.USER, (TextPart("Publish draft"),)),),
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(first.status, AgentRunStatus.APPROVAL_REQUIRED)
            waiting = tasks.transition(
                task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
                owner_id="owner-1", expected_version=task.version,
            )
            approval = approvals.approve(
                first.approval_id,
                owner_id="owner-1",
                tool_name="publish",
                call_id="crash-call",
                arguments={"query": "draft"},
            )
            self.assertEqual(approval.status, ApprovalStatus.APPROVED)
            tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=waiting.version,
            )

            async def fail_after_tool_result(messages, provider_state, pending_call_id):
                if messages[-1].role is MessageRole.TOOL:
                    raise RuntimeError("simulated checkpoint write failure")

            with self.assertRaisesRegex(RuntimeError, "checkpoint write failure"):
                await loop.resume_after_approval(
                    first.messages,
                    pending_tool_call_id="crash-call",
                    authorization=AuthorizationContext(),
                    task_id=task.task_id,
                    owner_id="owner-1",
                    checkpoint_callback=fail_after_tool_result,
                )
            self.assertEqual(executed, ["draft"])
            self.assertEqual(
                approvals.get(approval.approval_id, owner_id="owner-1").status,
                ApprovalStatus.CONSUMED,
            )
            recovered = await loop.resume_after_approval(
                first.messages,
                pending_tool_call_id="crash-call",
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(recovered.status, AgentRunStatus.COMPLETED)
            self.assertEqual(recovered.final_text, "done")
            self.assertEqual(executed, ["draft"])

    async def test_pending_tool_call_remains_blocked_without_exact_approval(self):
        registry = self.make_registry()
        executed = []

        async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.query)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=SearchArguments,
            handler=publish,
            accepts_context=True,
        )
        loop = ModelAgentLoop(ScriptedProvider(), registry, model="test-model")
        history = (
            ModelMessage(MessageRole.ASSISTANT, (), tool_calls=(
                ToolCall("call-pending", "publish", {"query": "draft"}),
            )),
        )
        result = await loop.resume_after_approval(
            history,
            pending_tool_call_id="call-pending",
            authorization=AuthorizationContext(),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, AgentRunStatus.APPROVAL_REQUIRED)
        self.assertEqual(executed, [])

    async def test_persistent_approval_is_requested_consumed_and_resumed(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "agent.sqlite3"
            tasks = SQLiteTaskRepository(database)
            task = tasks.create("publish task", owner_id="owner-1")
            task = tasks.transition(
                task.task_id, TaskStatus.PLANNING,
                owner_id="owner-1", expected_version=0,
            )
            task = tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=1,
            )
            approvals = SQLiteApprovalRepository(database)
            operations = SQLiteToolOperationRepository(database, b"l" * 32)
            registry = ModelToolRegistry(operation_repository=operations)
            executed = []

            async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
                executed.append(arguments.query)
                return "published"

            registry.register(
                spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
                arguments_model=SearchArguments,
                handler=publish,
            accepts_context=True,
            )
            provider = ScriptedProvider(
                tool_response(ToolCall("persistent-call", "publish", {"query": "draft"})),
                final_response("Publication complete."),
            )
            loop = ModelAgentLoop(
                provider, registry, model="test-model",
                approval_repository=approvals,
            )
            first = await loop.run(
                (ModelMessage(MessageRole.USER, (TextPart("Publish the draft"),)),),
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(first.status, AgentRunStatus.APPROVAL_REQUIRED)
            self.assertIsNotNone(first.approval_id)
            approval = approvals.get(first.approval_id, owner_id="owner-1")
            self.assertEqual(approval.status, ApprovalStatus.PENDING)

            task = tasks.transition(
                task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
                owner_id="owner-1", expected_version=2,
            )
            approved = approvals.approve(
                first.approval_id,
                owner_id="owner-1",
                tool_name="publish",
                call_id="persistent-call",
                arguments={"query": "draft"},
            )
            self.assertEqual(approved.status, ApprovalStatus.APPROVED)
            tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=3,
            )

            resumed = await loop.resume_after_approval(
                first.messages,
                pending_tool_call_id="persistent-call",
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(resumed.status, AgentRunStatus.COMPLETED)
            self.assertEqual(resumed.final_text, "Publication complete.")
            self.assertEqual(executed, ["draft"])
            self.assertEqual(
                approvals.get(first.approval_id, owner_id="owner-1").status,
                ApprovalStatus.CONSUMED,
            )

    async def test_multiple_side_effect_calls_resume_one_approval_at_a_time(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "multi-approval.sqlite3"
            tasks = SQLiteTaskRepository(database)
            task = tasks.create("publish and notify", owner_id="owner-1")
            task = tasks.transition(
                task.task_id, TaskStatus.PLANNING,
                owner_id="owner-1", expected_version=0,
            )
            task = tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=1,
            )
            approvals = SQLiteApprovalRepository(database)
            operations = SQLiteToolOperationRepository(database, b"l" * 32)
            registry = ModelToolRegistry(operation_repository=operations)
            executed = []

            async def publish(arguments: SearchArguments, context: ToolExecutionContext) -> str:
                executed.append(("publish", arguments.query))
                return "published"

            async def notify(arguments: SearchArguments, context: ToolExecutionContext) -> str:
                executed.append(("notify", arguments.query))
                return "notified"

            registry.register(
                spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
                arguments_model=SearchArguments,
                handler=publish,
            accepts_context=True,
            )
            registry.register(
                spec=ToolSpec("notify", "Notify subscribers", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
                arguments_model=SearchArguments,
                handler=notify,
            accepts_context=True,
            )
            provider = ScriptedProvider(
                tool_response(
                    ToolCall("publish-call", "publish", {"query": "draft"}),
                    ToolCall("notify-call", "notify", {"query": "release"}),
                ),
                final_response("Both actions completed."),
            )
            loop = ModelAgentLoop(
                provider, registry, model="test-model",
                approval_repository=approvals,
            )

            first = await loop.run(
                (ModelMessage(MessageRole.USER, (TextPart("Publish and notify"),)),),
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(first.status, AgentRunStatus.APPROVAL_REQUIRED)
            self.assertEqual(first.pending_tool.call_id, "publish-call")
            first_approval = approvals.get(first.approval_id, owner_id="owner-1")
            task = tasks.transition(
                task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
                owner_id="owner-1", expected_version=2,
            )
            approvals.approve(
                first_approval.approval_id, owner_id="owner-1",
                tool_name="publish", call_id="publish-call",
                arguments={"query": "draft"},
            )
            task = tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=3,
            )

            second = await loop.resume_after_approval(
                first.messages,
                pending_tool_call_id="publish-call",
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(second.status, AgentRunStatus.APPROVAL_REQUIRED)
            self.assertEqual(second.pending_tool.call_id, "notify-call")
            self.assertIsNotNone(second.approval_id)
            second_approval = approvals.get(
                second.approval_id, owner_id="owner-1"
            )
            self.assertEqual(second_approval.status, ApprovalStatus.PENDING)
            task = tasks.transition(
                task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
                owner_id="owner-1", expected_version=4,
            )
            approvals.approve(
                second_approval.approval_id, owner_id="owner-1",
                tool_name="notify", call_id="notify-call",
                arguments={"query": "release"},
            )
            task = tasks.transition(
                task.task_id, TaskStatus.RUNNING,
                owner_id="owner-1", expected_version=5,
            )

            third = await loop.resume_after_approval(
                second.messages,
                pending_tool_call_id="notify-call",
                authorization=AuthorizationContext(),
                task_id=task.task_id,
                owner_id="owner-1",
            )
            self.assertEqual(third.status, AgentRunStatus.COMPLETED)
            self.assertEqual(third.final_text, "Both actions completed.")
            self.assertEqual(
                executed,
                [("publish", "draft"), ("notify", "release")],
            )

    async def test_tool_call_limit_is_checked_before_any_call_in_batch_runs(self):
        registry = self.make_registry()
        executed = []

        async def search(arguments: SearchArguments) -> str:
            executed.append(arguments.query)
            return "result"

        registry.register(
            spec=ToolSpec("search", "Search", ToolRisk.READ_ONLY),
            arguments_model=SearchArguments,
            handler=search,
        )
        provider = ScriptedProvider(
            tool_response(
                ToolCall("call-1", "search", {"query": "one"}),
                ToolCall("call-2", "search", {"query": "two"}),
            )
        )
        loop = ModelAgentLoop(provider, registry, model="test-model", max_tool_calls=1)
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("Search"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.TOOL_LIMIT_REACHED)
        self.assertEqual(executed, [])

    async def test_malformed_duplicate_tool_call_ids_are_rejected(self):
        duplicate = ToolCall("same-id", "missing", {})
        provider = ScriptedProvider(
            tool_response(duplicate, duplicate),
        )
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.INVALID_PROVIDER_RESPONSE)
        self.assertEqual(result.error_kind, "duplicate_tool_call_id")

    async def test_reused_tool_call_id_across_turns_is_rejected(self):
        provider = ScriptedProvider(
            tool_response(ToolCall("reused", "missing", {})),
            tool_response(ToolCall("reused", "missing", {})),
        )
        loop = ModelAgentLoop(
            provider, ModelToolRegistry(), model="test-model", max_turns=3
        )
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.INVALID_PROVIDER_RESPONSE)
        self.assertEqual(result.error_kind, "reused_tool_call_id")

    async def test_provider_errors_are_normalized_in_result(self):
        provider = ScriptedProvider(
            ModelProviderError(
                kind=ProviderErrorKind.RATE_LIMIT,
                message="quota",
                retryable=True,
            )
        )
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model")
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.PROVIDER_ERROR)
        self.assertEqual(result.error_kind, "rate_limit")

    async def test_turn_limit_returns_bounded_partial_history(self):
        provider = ScriptedProvider(
            tool_response(ToolCall("call-3", "missing", {})),
            tool_response(ToolCall("call-4", "missing", {})),
        )
        loop = ModelAgentLoop(provider, ModelToolRegistry(), model="test-model", max_turns=1)
        result = await loop.run(
            (ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, AgentRunStatus.TURN_LIMIT_REACHED)
        self.assertEqual(result.model_calls, 1)


if __name__ == "__main__":
    unittest.main()

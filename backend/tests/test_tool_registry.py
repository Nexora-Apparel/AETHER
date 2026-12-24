import hashlib
import tempfile
import unittest
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from backend.app.models.contracts import ToolCall
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.persistence.sqlite_tool_operations import SQLiteToolOperationRepository
from backend.app.tools.policy import (
    AuthorizationContext,
    ToolRisk,
    ToolSpec,
)
from backend.app.tools.registry import (
    ModelToolExecutionStatus,
    ModelToolRegistry,
    ToolExecutionContext,
)


class LookupArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class PublishArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str


class ModelToolRegistryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "tools.sqlite3"
        self.task = SQLiteTaskRepository(self.database).create(
            "tool execution tests", owner_id="owner-1"
        )
        self.operations = SQLiteToolOperationRepository(self.database, b"o" * 32)

    async def test_read_only_tool_validates_and_executes(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def lookup(arguments: LookupArguments) -> str:
            return f"found:{arguments.query}"

        registry.register(
            spec=ToolSpec("lookup", "Look up public information", ToolRisk.READ_ONLY),
            arguments_model=LookupArguments,
            handler=lookup,
        )
        result = await registry.execute(
            ToolCall("call-1", "lookup", {"query": "weather"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertEqual(result.content, "found:weather")

    async def test_external_side_effect_requires_explicit_approval(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        executed = []

        async def publish(arguments: PublishArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.content)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish approved content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=PublishArguments,
            handler=publish,
            accepts_context=True,
        )
        result = await registry.execute(
            ToolCall("call-2", "publish", {"content": "hello"}),
            authorization=AuthorizationContext(),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(executed, [])

    async def test_approved_side_effect_executes(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        executed = []
        idempotency_keys = []

        async def publish(arguments: PublishArguments, context: ToolExecutionContext) -> str:
            executed.append(arguments.content)
            idempotency_keys.append(context.idempotency_key)
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish approved content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=PublishArguments,
            handler=publish,
            accepts_context=True,
        )
        result = await registry.execute(
            ToolCall("call-3", "publish", {"content": "approved"}),
            authorization=AuthorizationContext(approved_tool_calls=frozenset({("publish", "call-3")})),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertEqual(executed, ["approved"])
        self.assertEqual(
            idempotency_keys,
            ["aether:" + hashlib.sha256(f"{self.task.task_id}:call-3".encode()).hexdigest()],
        )

    async def test_write_tool_requires_task_identity_even_when_approved(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        executed = []

        async def publish(arguments: PublishArguments, context: ToolExecutionContext) -> str:
            executed.append(context.idempotency_key)
            return "published"

        registry.register(
            spec=ToolSpec(
                "publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT,
                supports_idempotency_key=True,
            ),
            arguments_model=PublishArguments,
            handler=publish,
            accepts_context=True,
        )
        result = await registry.execute(
            ToolCall("call-no-task", "publish", {"content": "draft"}),
            authorization=AuthorizationContext(
                approved_tool_calls=frozenset({("publish", "call-no-task")})
            ),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.DENIED)
        self.assertEqual(executed, [])

    async def test_write_tool_registration_requires_idempotency_contract(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def publish(arguments: PublishArguments) -> str:
            return "published"

        with self.assertRaisesRegex(ValueError, "idempotency-key"):
            registry.register(
                spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT),
                arguments_model=PublishArguments,
                handler=publish,
            )

    async def test_named_plan_approval_cannot_authorize_model_tool_call(self):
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
        result = await registry.execute(
            ToolCall("call-not-approved", "publish", {"content": "draft"}),
            authorization=AuthorizationContext(
                approved_tool_names=frozenset({"publish"})
            ),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(executed, [])

    async def test_approval_for_different_call_id_does_not_authorize(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def publish(arguments: PublishArguments, context: ToolExecutionContext) -> str:
            return "published"

        registry.register(
            spec=ToolSpec("publish", "Publish content", ToolRisk.EXTERNAL_SIDE_EFFECT, supports_idempotency_key=True),
            arguments_model=PublishArguments,
            handler=publish,
            accepts_context=True,
        )
        result = await registry.execute(
            ToolCall("call-current", "publish", {"content": "draft"}),
            authorization=AuthorizationContext(
                approved_tool_calls=frozenset({("publish", "call-other")})
            ),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.APPROVAL_REQUIRED)

    async def test_invalid_or_extra_arguments_never_reach_handler(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        executed = []

        async def lookup(arguments: LookupArguments) -> str:
            executed.append(arguments.query)
            return "ok"

        registry.register(
            spec=ToolSpec("lookup", "Look up public information", ToolRisk.READ_ONLY),
            arguments_model=LookupArguments,
            handler=lookup,
        )
        result = await registry.execute(
            ToolCall("call-4", "lookup", {"query": "x", "unexpected": "value"}),
            authorization=AuthorizationContext(),
            task_id=self.task.task_id,
            owner_id="owner-1",
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.INVALID_ARGUMENTS)
        self.assertEqual(executed, [])

    async def test_invalid_side_effect_arguments_are_rejected_before_approval(self):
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
        result = await registry.execute(
            ToolCall("call-invalid", "publish", {"unexpected": "field"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.INVALID_ARGUMENTS)
        self.assertEqual(executed, [])

    async def test_unknown_tool_is_not_executed(self):
        registry = ModelToolRegistry(operation_repository=self.operations)
        result = await registry.execute(
            ToolCall("call-5", "shell", {"command": "echo unsafe"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.NOT_FOUND)

    async def test_duplicate_registration_is_rejected(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def lookup(arguments: LookupArguments) -> str:
            return arguments.query

        spec = ToolSpec("lookup", "Look up data", ToolRisk.READ_ONLY)
        registry.register(spec=spec, arguments_model=LookupArguments, handler=lookup)
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register(spec=spec, arguments_model=LookupArguments, handler=lookup)

    async def test_handler_exception_is_sanitized(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def lookup(arguments: LookupArguments) -> str:
            raise RuntimeError("contains private data")

        registry.register(
            spec=ToolSpec("lookup", "Look up data", ToolRisk.READ_ONLY),
            arguments_model=LookupArguments,
            handler=lookup,
        )
        result = await registry.execute(
            ToolCall("call-6", "lookup", {"query": "x"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.FAILED)
        self.assertNotIn("private data", result.content)

    async def test_emergency_lockdown_denies_even_read_only_tools(self):
        registry = ModelToolRegistry(operation_repository=self.operations)

        async def lookup(arguments: LookupArguments) -> str:
            return arguments.query

        registry.register(
            spec=ToolSpec("lookup", "Look up data", ToolRisk.READ_ONLY),
            arguments_model=LookupArguments,
            handler=lookup,
        )
        result = await registry.execute(
            ToolCall("call-7", "lookup", {"query": "x"}),
            authorization=AuthorizationContext(emergency_lockdown=True),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.DENIED)


if __name__ == "__main__":
    unittest.main()

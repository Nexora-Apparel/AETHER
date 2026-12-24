import unittest

from pydantic import BaseModel, ConfigDict

from backend.app.models.contracts import ToolCall
from backend.app.tools.registry import ToolAccess, ToolExecutionStatus, ToolRegistry


class LookupArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str


class PublishArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str


class ToolRegistryTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_tool_validates_and_executes(self):
        registry = ToolRegistry()

        async def lookup(arguments: LookupArguments) -> str:
            return f"found:{arguments.query}"

        registry.register(name="lookup", description="Look up public information",
                          arguments_model=LookupArguments, handler=lookup)
        result = await registry.execute(ToolCall("call-1", "lookup", {"query": "weather"}))
        self.assertEqual(result.status, ToolExecutionStatus.SUCCEEDED)
        self.assertEqual(result.content, "found:weather")

    async def test_side_effect_is_blocked_without_host_approval(self):
        registry = ToolRegistry()
        executed = []

        async def publish(arguments: PublishArguments) -> str:
            executed.append(arguments.content)
            return "published"

        registry.register(name="publish", description="Publish approved content",
                          arguments_model=PublishArguments, handler=publish,
                          access=ToolAccess.SIDE_EFFECT)
        result = await registry.execute(ToolCall("call-2", "publish", {"content": "hello"}))
        self.assertEqual(result.status, ToolExecutionStatus.APPROVAL_REQUIRED)
        self.assertEqual(executed, [])

    async def test_side_effect_runs_only_when_orchestrator_grants_approval(self):
        registry = ToolRegistry()
        executed = []

        async def publish(arguments: PublishArguments) -> str:
            executed.append(arguments.content)
            return "published"

        registry.register(name="publish", description="Publish approved content",
                          arguments_model=PublishArguments, handler=publish,
                          access=ToolAccess.SIDE_EFFECT)
        result = await registry.execute(
            ToolCall("call-3", "publish", {"content": "approved"}), approval_granted=True
        )
        self.assertEqual(result.status, ToolExecutionStatus.SUCCEEDED)
        self.assertEqual(executed, ["approved"])

    async def test_invalid_or_extra_arguments_never_reach_handler(self):
        registry = ToolRegistry()
        executed = []

        async def lookup(arguments: LookupArguments) -> str:
            executed.append(arguments.query)
            return "ok"

        registry.register(name="lookup", description="Look up public information",
                          arguments_model=LookupArguments, handler=lookup)
        result = await registry.execute(
            ToolCall("call-4", "lookup", {"query": "x", "unexpected": "value"})
        )
        self.assertEqual(result.status, ToolExecutionStatus.INVALID_ARGUMENTS)
        self.assertEqual(executed, [])

    async def test_unknown_tool_is_not_executed(self):
        registry = ToolRegistry()
        result = await registry.execute(ToolCall("call-5", "shell", {"command": "echo unsafe"}))
        self.assertEqual(result.status, ToolExecutionStatus.NOT_FOUND)

    async def test_duplicate_registration_is_rejected(self):
        registry = ToolRegistry()

        async def lookup(arguments: LookupArguments) -> str:
            return arguments.query

        registry.register(name="lookup", description="Look up data",
                          arguments_model=LookupArguments, handler=lookup)
        with self.assertRaisesRegex(ValueError, "already registered"):
            registry.register(name="lookup", description="Duplicate",
                              arguments_model=LookupArguments, handler=lookup)

    async def test_handler_exception_is_sanitized(self):
        registry = ToolRegistry()

        async def lookup(arguments: LookupArguments) -> str:
            raise RuntimeError("contains private data")

        registry.register(name="lookup", description="Look up data",
                          arguments_model=LookupArguments, handler=lookup)
        result = await registry.execute(ToolCall("call-6", "lookup", {"query": "x"}))
        self.assertEqual(result.status, ToolExecutionStatus.FAILED)
        self.assertNotIn("private data", result.content)


if __name__ == "__main__":
    unittest.main()

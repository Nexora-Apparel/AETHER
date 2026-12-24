import json
import unittest

from backend.app.models.contracts import ToolCall
from backend.app.tools.builtin import register_builtin_tools
from backend.app.tools.policy import AuthorizationContext
from backend.app.tools.registry import ModelToolExecutionStatus, ModelToolRegistry


class BuiltinToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.registry = ModelToolRegistry()
        register_builtin_tools(self.registry)

    async def test_calculator_evaluates_basic_arithmetic(self):
        result = await self.registry.execute(
            ToolCall("calc-1", "calculate", {"expression": "(12 + 8) * 3 / 2"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertEqual(json.loads(result.content)["result"], "30")

    async def test_calculator_rejects_code_and_names(self):
        for expression in ("__import__('os').system('id')", "open('/etc/passwd')", "x + 1"):
            with self.subTest(expression=expression):
                result = await self.registry.execute(
                    ToolCall("calc-2", "calculate", {"expression": expression}),
                    authorization=AuthorizationContext(),
                )
                self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
                self.assertIn("error", json.loads(result.content))

    async def test_calculator_rejects_excessive_exponents_and_non_finite_values(self):
        for expression in ("2 ** 101", "1e999", "(-1) ** 0.5"):
            with self.subTest(expression=expression):
                result = await self.registry.execute(
                    ToolCall("calc-3", "calculate", {"expression": expression}),
                    authorization=AuthorizationContext(),
                )
                self.assertIn("error", json.loads(result.content))

    async def test_text_statistics_are_deterministic(self):
        result = await self.registry.execute(
            ToolCall("stats-1", "text_statistics", {"text": "one two\nthree"}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertEqual(
            json.loads(result.content),
            {"characters": 13, "utf8_bytes": 13, "words": 3, "lines": 2},
        )

    async def test_utc_time_tool_returns_timezone_aware_timestamp(self):
        result = await self.registry.execute(
            ToolCall("time-1", "current_utc_time", {}),
            authorization=AuthorizationContext(),
        )
        self.assertEqual(result.status, ModelToolExecutionStatus.SUCCEEDED)
        self.assertTrue(json.loads(result.content)["utc"].endswith("+00:00"))

    async def test_builtin_tools_are_read_only_and_registered(self):
        definitions = {item.name for item in self.registry.definitions()}
        self.assertEqual(
            definitions,
            {"calculate", "current_utc_time", "text_statistics"},
        )


if __name__ == "__main__":
    unittest.main()

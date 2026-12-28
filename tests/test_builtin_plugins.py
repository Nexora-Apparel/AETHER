from __future__ import annotations

import unittest

from cloudflare.src.builtin_plugins import (
    CalculationError,
    build_builtin_registry,
    calculate_expression,
    calculator_context,
)


class SafeCalculatorTests(unittest.TestCase):
    def test_basic_arithmetic_and_precedence(self):
        self.assertEqual(calculate_expression("2 + 3 * 4"), "14")
        self.assertEqual(calculate_expression("(20 - 5) / 3"), "5")
        self.assertEqual(calculate_expression("2 ** 8"), "256")
        self.assertEqual(calculate_expression("10 % 3"), "1")

    def test_decimal_results_are_normalized(self):
        self.assertEqual(calculate_expression("0.1 + 0.2"), "0.3")
        self.assertEqual(calculate_expression("7 / 2"), "3.5")

    def test_rejects_code_and_unsupported_syntax(self):
        for expression in [
            "__import__('os').system('id')",
            "open('/etc/passwd')",
            "2 < 3",
            "[1, 2, 3]",
            "2 ** 100",
            "1 / 0",
        ]:
            with self.subTest(expression=expression):
                with self.assertRaises(CalculationError):
                    calculate_expression(expression)

    def test_rejects_empty_and_oversized_input(self):
        with self.assertRaises(CalculationError):
            calculate_expression(" ")
        with self.assertRaises(CalculationError):
            calculate_expression("1" * 201)


class BuiltinPluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_calculator_runs_through_registered_plugin(self):
        registry = build_builtin_registry()
        result = await registry.execute(
            "calculator",
            "calculate",
            {"expression": "(19 * 8) + 4"},
            calculator_context("owner-1"),
        )
        self.assertEqual(result, {"result": "156"})

    async def test_unknown_calculator_arguments_are_rejected(self):
        registry = build_builtin_registry()
        from cloudflare.src.plugin_registry import PluginInputError
        with self.assertRaises(PluginInputError):
            await registry.execute(
                "calculator",
                "calculate",
                {"expression": "2 + 2", "extra": "not allowed"},
                calculator_context("owner-1"),
            )


if __name__ == "__main__":
    unittest.main()

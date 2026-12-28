"""Safe built-in capabilities used by AETHER's function-calling runtime."""
from __future__ import annotations

import ast
import operator
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

try:
    from .plugin_registry import (
        PluginAction, PluginExecutionContext, PluginManifest, PluginRegistry,
    )
except ImportError:
    from plugin_registry import (
        PluginAction, PluginExecutionContext, PluginManifest, PluginRegistry,
    )


class CalculationError(ValueError):
    pass


_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def calculate_expression(expression: str) -> str:
    """Evaluate a small arithmetic expression without eval or arbitrary code."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 200:
        raise CalculationError("Enter a calculation up to 200 characters.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        raise CalculationError("That calculation could not be understood.") from None

    def visit(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            try:
                value = Decimal(str(node.value))
            except InvalidOperation:
                raise CalculationError("That number is not valid.") from None
            if not value.is_finite() or abs(value) > Decimal("1e100"):
                raise CalculationError("That number is outside the supported range.")
            return value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _UNARY[type(node.op)](visit(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Pow):
                if right != right.to_integral_value() or abs(right) > 12:
                    raise CalculationError("Powers must use whole-number exponents from -12 to 12.")
            try:
                return _BINARY[type(node.op)](left, right)
            except (ArithmeticError, InvalidOperation, ZeroDivisionError):
                raise CalculationError("That calculation is undefined.") from None
        raise CalculationError("Only basic arithmetic is supported.")

    try:
        with localcontext() as context:
            context.prec = 28
            result = visit(tree)
    except (ArithmeticError, InvalidOperation):
        raise CalculationError("That calculation is undefined.") from None
    if not result.is_finite() or abs(result) > Decimal("1e100"):
        raise CalculationError("The result is outside the supported range.")
    normalized = format(result.normalize(), "f")
    return normalized.rstrip("0").rstrip(".") if "." in normalized else normalized


def build_builtin_registry() -> PluginRegistry:
    registry = PluginRegistry()

    async def calculate(arguments: dict[str, Any]) -> dict[str, str]:
        return {"result": calculate_expression(arguments["expression"])}

    manifest = PluginManifest(
        plugin_id="calculator",
        name="Calculator",
        description="Perform accurate basic arithmetic when a calculation is needed.",
        version="1.0.0",
        actions=(
            PluginAction(
                name="calculate",
                description="Evaluate a basic arithmetic expression.",
                input_schema={
                    "type": "object",
                    "properties": {"expression": {"type": "string", "minLength": 1, "maxLength": 200}},
                    "required": ["expression"],
                    "additionalProperties": False,
                },
            ),
        ),
    )
    registry.register(manifest, {"calculate": calculate})
    return registry


def calculator_context(owner_id: str) -> PluginExecutionContext:
    return PluginExecutionContext(
        owner_id=owner_id,
        plugin_id="calculator",
        enabled=True,
        granted_permissions=frozenset(),
        approval_granted=False,
    )

"""Safe, deterministic local tools available without network access."""
from __future__ import annotations

import ast
import json
import math
import operator
from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from backend.app.tools.policy import ToolRisk, ToolSpec
from backend.app.tools.registry import ModelToolRegistry


class CalculatorArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str = Field(min_length=1, max_length=200)


class CurrentTimeArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TextStatisticsArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=20_000)


_BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _evaluate(node: ast.AST, depth: int = 0) -> float:
    if depth > 16:
        raise ValueError("expression is too deeply nested")
    if isinstance(node, ast.Expression):
        return _evaluate(node.body, depth + 1)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("only finite numeric literals are supported")
        value = float(node.value)
    elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPERATORS:
        value = _UNARY_OPERATORS[type(node.op)](_evaluate(node.operand, depth + 1))
    elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPERATORS:
        left = _evaluate(node.left, depth + 1)
        right = _evaluate(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("exponent magnitude exceeds the safe limit")
        value = _BINARY_OPERATORS[type(node.op)](left, right)
    else:
        raise ValueError("only basic arithmetic operators are allowed")
    if isinstance(value, complex) or not math.isfinite(value) or abs(value) > 1e100:
        raise ValueError("calculation result is outside the supported range")
    return value


async def _calculate(arguments: CalculatorArguments) -> str:
    try:
        tree = ast.parse(arguments.expression, mode="eval")
        result = _evaluate(tree)
    except (SyntaxError, ArithmeticError, OverflowError, ValueError):
        return json.dumps({"error": "invalid or unsupported arithmetic expression"})
    return json.dumps({"expression": arguments.expression, "result": format(result, ".12g")})


async def _current_time(_: CurrentTimeArguments) -> str:
    return json.dumps({"utc": datetime.now(timezone.utc).isoformat()})


async def _text_statistics(arguments: TextStatisticsArguments) -> str:
    value = arguments.text
    return json.dumps({
        "characters": len(value),
        "utf8_bytes": len(value.encode("utf-8")),
        "words": len(value.split()),
        "lines": len(value.splitlines()),
    })


def register_builtin_tools(registry: ModelToolRegistry) -> None:
    """Register offline read-only utilities; no filesystem or network access."""
    registry.register(
        spec=ToolSpec(
            "calculate",
            "Evaluate a basic arithmetic expression using safe numeric operators only.",
            ToolRisk.READ_ONLY,
        ),
        arguments_model=CalculatorArguments,
        handler=_calculate,
    )
    registry.register(
        spec=ToolSpec(
            "current_utc_time",
            "Return the current UTC time from the worker host.",
            ToolRisk.READ_ONLY,
        ),
        arguments_model=CurrentTimeArguments,
        handler=_current_time,
    )
    registry.register(
        spec=ToolSpec(
            "text_statistics",
            "Count characters, UTF-8 bytes, words, and lines in supplied text.",
            ToolRisk.READ_ONLY,
        ),
        arguments_model=TextStatisticsArguments,
        handler=_text_statistics,
    )

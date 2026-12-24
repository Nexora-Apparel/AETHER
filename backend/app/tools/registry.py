"""Typed, approval-aware registry for trusted AETHER tools.

Model-supplied arguments are validated by Pydantic before handlers run. The
model cannot grant approval: the orchestrator must pass approval_granted from
a separately authenticated approval record. This registry is not a sandbox.
"""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from backend.app.models.contracts import ToolCall, ToolDefinition


Arguments = TypeVar("Arguments", bound=BaseModel)
ToolHandler = Callable[[BaseModel], Awaitable[str]]
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class ToolAccess(StrEnum):
    READ_ONLY = "read_only"
    SIDE_EFFECT = "side_effect"


class ToolExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    APPROVAL_REQUIRED = "approval_required"
    INVALID_ARGUMENTS = "invalid_arguments"
    NOT_FOUND = "not_found"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ToolExecutionResult:
    call_id: str
    tool_name: str
    status: ToolExecutionStatus
    content: str


@dataclass(frozen=True, slots=True)
class _RegisteredTool:
    definition: ToolDefinition
    arguments_model: type[BaseModel]
    handler: ToolHandler
    access: ToolAccess


class ToolRegistry:
    """In-memory registry; only application-owned handlers may be registered."""

    def __init__(self) -> None:
        self._tools: dict[str, _RegisteredTool] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        arguments_model: type[Arguments],
        handler: Callable[[Arguments], Awaitable[str]],
        access: ToolAccess = ToolAccess.READ_ONLY,
    ) -> None:
        if not _TOOL_NAME.fullmatch(name):
            raise ValueError("tool name must be lowercase snake_case, at most 64 characters")
        if not description.strip():
            raise ValueError("tool description must not be empty")
        if name in self._tools:
            raise ValueError(f"tool {name!r} is already registered")
        if not issubclass(arguments_model, BaseModel):
            raise TypeError("arguments_model must be a Pydantic BaseModel")
        definition = ToolDefinition(
            name=name,
            description=description,
            input_schema=arguments_model.model_json_schema(),
        )
        self._tools[name] = _RegisteredTool(
            definition=definition,
            arguments_model=arguments_model,
            handler=handler,
            access=access,
        )

    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(
            self._tools[name].definition for name in sorted(self._tools)
        )

    async def execute(
        self,
        call: ToolCall,
        *,
        approval_granted: bool = False,
    ) -> ToolExecutionResult:
        registered = self._tools.get(call.name)
        if registered is None:
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.NOT_FOUND,
                "Tool is not registered.",
            )
        if registered.access is ToolAccess.SIDE_EFFECT and not approval_granted:
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.APPROVAL_REQUIRED,
                "This action requires user approval before execution.",
            )
        if not isinstance(call.arguments, Mapping):
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.INVALID_ARGUMENTS,
                "Tool arguments must be a JSON object.",
            )
        try:
            arguments = registered.arguments_model.model_validate(dict(call.arguments))
        except ValidationError:
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.INVALID_ARGUMENTS,
                "Tool arguments did not match the registered schema.",
            )
        try:
            output = await registered.handler(arguments)
        except Exception:
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.FAILED,
                "Tool execution failed; sensitive exception details were withheld.",
            )
        if not isinstance(output, str):
            return ToolExecutionResult(
                call.call_id, call.name, ToolExecutionStatus.FAILED,
                "Tool handler returned an invalid result type.",
            )
        return ToolExecutionResult(
            call.call_id, call.name, ToolExecutionStatus.SUCCEEDED, output
        )

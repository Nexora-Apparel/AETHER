"""Typed model-tool adapter registry with fail-closed authorization.

This registry bridges provider-neutral model tool calls to explicitly
registered application handlers. Pydantic validates arguments; AETHER's
central tool policy decides whether an invocation is allowed. It is not a
sandbox and must contain only trusted application-owned handlers.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from backend.app.models.contracts import ToolCall, ToolDefinition
from backend.app.persistence.sqlite_approvals import SQLiteApprovalRepository
from backend.app.persistence.sqlite_tool_operations import (
    SQLiteToolOperationRepository,
    ToolOperationConflict,
    ToolOperationIntegrityError,
    ToolOperationStatus,
)
from backend.app.persistence.sqlite_tool_operations import (
    SQLiteToolOperationRepository,
    ToolOperationConflict,
    ToolOperationError,
    ToolOperationStatus,
)
from backend.app.tools.policy import (
    AuthorizationContext,
    Decision,
    ToolSpec,
    ToolRisk,
    authorize_tool,
)


Arguments = TypeVar("Arguments", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class ToolExecutionContext:
    task_id: str
    owner_id: str
    call_id: str
    idempotency_key: str


ToolHandler = (
    Callable[[BaseModel], Awaitable[str]]
    | Callable[[BaseModel, ToolExecutionContext], Awaitable[str]]
)
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


class ModelToolExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    APPROVAL_REQUIRED = "approval_required"
    DENIED = "denied"
    INVALID_ARGUMENTS = "invalid_arguments"
    NOT_FOUND = "not_found"
    FAILED = "failed"
    RECONCILIATION_REQUIRED = "reconciliation_required"
    RECONCILIATION_REQUIRED = "reconciliation_required"


@dataclass(frozen=True, slots=True)
class ModelToolExecutionResult:
    call_id: str
    tool_name: str
    status: ModelToolExecutionStatus
    content: str


@dataclass(frozen=True, slots=True)
class _RegisteredModelTool:
    definition: ToolDefinition
    spec: ToolSpec
    arguments_model: type[BaseModel]
    handler: ToolHandler
    accepts_context: bool


class ModelToolRegistry:
    """Provider-facing tool definitions and validated asynchronous dispatch."""

    def __init__(
        self,
        *,
        operation_repository: SQLiteToolOperationRepository | None = None,
    ) -> None:
        self._tools: dict[str, _RegisteredModelTool] = {}
        self._operation_repository = operation_repository

    def register(
        self,
        *,
        spec: ToolSpec,
        arguments_model: type[Arguments],
        handler: Callable[..., Awaitable[str]],
        accepts_context: bool = False,
    ) -> None:
        if spec.risk is not ToolRisk.READ_ONLY:
            if not spec.supports_idempotency_key:
                raise ValueError("write-capable tools must declare idempotency-key support")
            if not accepts_context:
                raise ValueError("write-capable tools must accept ToolExecutionContext")
            if self._operation_repository is None:
                raise ValueError("write-capable tools require a durable operation ledger")
        if not _TOOL_NAME.fullmatch(spec.name):
            raise ValueError("tool name must be lowercase snake_case, at most 64 characters")
        if spec.name in self._tools:
            raise ValueError(f"tool {spec.name!r} is already registered")
        if not isinstance(arguments_model, type) or not issubclass(arguments_model, BaseModel):
            raise TypeError("arguments_model must be a Pydantic BaseModel class")
        definition = ToolDefinition(
            name=spec.name,
            description=spec.description,
            input_schema=arguments_model.model_json_schema(),
        )
        self._tools[spec.name] = _RegisteredModelTool(
            definition=definition,
            spec=spec,
            arguments_model=arguments_model,
            handler=handler,
            accepts_context=accepts_context,
        )

    def definitions(self) -> tuple[ToolDefinition, ...]:
        return tuple(self._tools[name].definition for name in sorted(self._tools))

    async def execute(
        self,
        call: ToolCall,
        *,
        authorization: AuthorizationContext,
        approval_repository: SQLiteApprovalRepository | None = None,
        task_id: str | None = None,
        owner_id: str | None = None,
        operation_repository: SQLiteToolOperationRepository | None = None,
    ) -> ModelToolExecutionResult:
        operation_repository = operation_repository or self._operation_repository
        registered = self._tools.get(call.name)
        if registered is None:
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.NOT_FOUND,
                "Tool is not registered.",
            )

        if not isinstance(call.arguments, Mapping):
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.INVALID_ARGUMENTS,
                "Tool arguments must be a JSON object.",
            )
        try:
            arguments = registered.arguments_model.model_validate(dict(call.arguments))
        except ValidationError:
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.INVALID_ARGUMENTS,
                "Tool arguments did not match the registered schema.",
            )
        idempotency_key = None
        if registered.spec.risk is not ToolRisk.READ_ONLY and registered.accepts_context:
            if not task_id or not owner_id:
                return ModelToolExecutionResult(
                    call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                    "Task identity is required for idempotent write execution.",
                )
            idempotency_key = "aether:" + hashlib.sha256(
                f"{task_id}:{call.call_id}".encode("utf-8")
            ).hexdigest()
            if operation_repository is not None:
                try:
                    existing_operation = operation_repository.lookup(
                        idempotency_key,
                        task_id=task_id,
                        owner_id=owner_id,
                        tool_name=call.name,
                        call_id=call.call_id,
                        arguments=dict(call.arguments),
                    )
                except ToolOperationConflict:
                    return ModelToolExecutionResult(
                        call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                        "Idempotency key does not match the registered operation.",
                    )
                except ToolOperationError:
                    return ModelToolExecutionResult(
                        call.call_id, call.name, ModelToolExecutionStatus.FAILED,
                        "Operation ledger could not be read.",
                    )
                if existing is not None:
                    if existing.status is ToolOperationStatus.SUCCEEDED:
                        return ModelToolExecutionResult(
                            call.call_id, call.name, ModelToolExecutionStatus.SUCCEEDED,
                            existing.result or "",
                        )
                    if existing.status in {
                        ToolOperationStatus.STARTED, ToolOperationStatus.UNCERTAIN,
                    }:
                        return ModelToolExecutionResult(
                            call.call_id, call.name,
                            ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                            "External operation outcome is uncertain; manual reconciliation is required.",
                        )

        if registered.accepts_context and idempotency_key is None:
            if not task_id or not owner_id:
                return ModelToolExecutionResult(
                    call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                    "Task identity is required for context-aware tool execution.",
                )
            idempotency_key = "aether:" + hashlib.sha256(
                f"{task_id}:{call.call_id}".encode("utf-8")
            ).hexdigest()

        decision = authorize_tool(registered.spec, authorization, call_id=call.call_id)
        if decision.decision is Decision.DENY:
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                decision.reason,
            )

        execution_context = None
        operation = None
        reconciled_retry = False
        is_write = registered.spec.risk is not ToolRisk.READ_ONLY
        if is_write:
            if not task_id or not owner_id:
                return ModelToolExecutionResult(
                    call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                    "Task identity is required for idempotent write execution.",
                )
            if self._operation_repository is None:
                return ModelToolExecutionResult(
                    call.call_id, call.name, ModelToolExecutionStatus.DENIED,
                    "Durable operation ledger is required for write execution.",
                )
            idempotency_key = "aether:" + hashlib.sha256(
                f"{task_id}:{call.call_id}".encode("utf-8")
            ).hexdigest()
            execution_context = ToolExecutionContext(
                task_id=task_id,
                owner_id=owner_id,
                call_id=call.call_id,
                idempotency_key=idempotency_key,
            )
            try:
                operation = self._operation_repository.lookup(
                    idempotency_key,
                    task_id=task_id,
                    owner_id=owner_id,
                    tool_name=call.name,
                    call_id=call.call_id,
                    arguments=dict(call.arguments),
                )
            except (ToolOperationConflict, ToolOperationIntegrityError):
                return ModelToolExecutionResult(
                    call.call_id, call.name,
                    ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                    "Stored external operation needs owner reconciliation.",
                )
            if operation is not None:
                if operation.status is ToolOperationStatus.SUCCEEDED:
                    if operation.result is None:
                        return ModelToolExecutionResult(
                            call.call_id, call.name,
                            ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                            "Completed operation has no recoverable result.",
                        )
                    return ModelToolExecutionResult(
                        call.call_id, call.name,
                        ModelToolExecutionStatus.SUCCEEDED, operation.result,
                    )
                if operation.status is ToolOperationStatus.UNCERTAIN:
                    return ModelToolExecutionResult(
                        call.call_id, call.name,
                        ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                        "External operation outcome is uncertain; reconcile before retrying.",
                    )
                if operation.status is ToolOperationStatus.RETRYABLE:
                    reconciled_retry = True
                    authorization = replace(
                        authorization,
                        approved_tool_calls=authorization.approved_tool_calls
                        | frozenset({(call.name, call.call_id)}),
                    )
                    decision = authorize_tool(
                        registered.spec, authorization, call_id=call.call_id
                    )

        if decision.decision is Decision.REQUIRE_APPROVAL:
            if approval_repository is not None and task_id and owner_id:
                consumed = approval_repository.consume(
                    task_id,
                    owner_id=owner_id,
                    tool_name=call.name,
                    call_id=call.call_id,
                    arguments=dict(call.arguments),
                )
                if consumed:
                    authorization = replace(
                        authorization,
                        approved_tool_calls=authorization.approved_tool_calls
                        | frozenset({(call.name, call.call_id)}),
                    )
                    decision = authorize_tool(
                        registered.spec, authorization, call_id=call.call_id
                    )
            if decision.decision is Decision.REQUIRE_APPROVAL:
                return ModelToolExecutionResult(
                    call.call_id, call.name, ModelToolExecutionStatus.APPROVAL_REQUIRED,
                    decision.reason,
                )

        if is_write and self._operation_repository is not None:
            try:
                if operation is None or reconciled_retry:
                    self._operation_repository.begin(
                        execution_context.idempotency_key,
                        task_id=task_id,
                        owner_id=owner_id,
                        tool_name=call.name,
                        call_id=call.call_id,
                        arguments=dict(call.arguments),
                    )
            except ToolOperationConflict:
                return ModelToolExecutionResult(
                    call.call_id, call.name,
                    ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                    "External operation cannot be safely started again.",
                )

        try:
            if registered.accepts_context:
                output = await registered.handler(arguments, execution_context)
            else:
                output = await registered.handler(arguments)
        except Exception:
            if is_write and execution_context is not None:
                try:
                    self._operation_repository.mark_uncertain(
                        execution_context.idempotency_key,
                        owner_id=owner_id,
                    )
                except Exception:
                    pass
                return ModelToolExecutionResult(
                    call.call_id, call.name,
                    ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                    "External operation outcome is uncertain; reconcile before retrying.",
                )
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.FAILED,
                "Tool execution failed; sensitive exception details were withheld.",
            )
        if not isinstance(output, str):
            if is_write and execution_context is not None:
                self._operation_repository.mark_uncertain(
                    execution_context.idempotency_key,
                    owner_id=owner_id,
                )
                return ModelToolExecutionResult(
                    call.call_id, call.name,
                    ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                    "External operation returned an invalid result; reconcile before retrying.",
                )
            return ModelToolExecutionResult(
                call.call_id, call.name, ModelToolExecutionStatus.FAILED,
                "Tool handler returned an invalid result type.",
            )
        if is_write and execution_context is not None:
            try:
                self._operation_repository.complete(
                    execution_context.idempotency_key,
                    output,
                    owner_id=owner_id,
                )
            except Exception:
                try:
                    self._operation_repository.mark_uncertain(
                        execution_context.idempotency_key,
                        owner_id=owner_id,
                    )
                except Exception:
                    pass
                return ModelToolExecutionResult(
                    call.call_id, call.name,
                    ModelToolExecutionStatus.RECONCILIATION_REQUIRED,
                    "External operation result could not be committed; reconcile before retrying.",
                )
        return ModelToolExecutionResult(
            call.call_id, call.name, ModelToolExecutionStatus.SUCCEEDED, output
        )

            call.call_id, call.name, ModelToolExecutionStatus.SUCCEEDED, output
        )

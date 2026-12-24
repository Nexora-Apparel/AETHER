"""Deterministic in-process tool runtime for offline development.

The runtime executes only explicitly registered callables and checks the
fail-closed authorization policy immediately before each invocation. It is not
an OS/process/network sandbox; untrusted code must never be registered here.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Callable, Mapping

from backend.app.orchestration.plan import ExecutionPlan, PlanStep
from backend.app.tools.policy import (
    AuthorizationContext,
    Decision,
    ToolSpec,
    authorize_tool,
)


ToolHandler = Callable[[Mapping[str, object], Mapping[str, object]], object]


class StepExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    FAILED = "failed"
    BLOCKED = "blocked"


class PlanExecutionStatus(StrEnum):
    SUCCEEDED = "succeeded"
    WAITING_FOR_APPROVAL = "waiting_for_approval"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class RegisteredTool:
    spec: ToolSpec
    handler: ToolHandler


@dataclass(frozen=True, slots=True)
class StepExecution:
    step_id: str
    tool_name: str
    status: StepExecutionStatus
    output: object | None = None
    reason: str | None = None
    error_type: str | None = None


@dataclass(frozen=True, slots=True)
class PlanExecution:
    status: PlanExecutionStatus
    steps: tuple[StepExecution, ...]
    outputs: Mapping[str, object]


class ToolRegistry:
    """Explicit allowlist of in-process tools; unknown names never execute."""

    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(self, spec: ToolSpec, handler: ToolHandler) -> None:
        key = spec.name.casefold()
        if key in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        if not callable(handler):
            raise ValueError("tool handler must be callable")
        self._tools[key] = RegisteredTool(spec=spec, handler=handler)

    def get(self, name: str) -> RegisteredTool | None:
        return self._tools.get(name.casefold())


class LocalPlanRunner:
    """Run a validated plan sequentially with authorization at each step."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def run(
        self,
        plan: ExecutionPlan,
        *,
        authorization: AuthorizationContext,
    ) -> PlanExecution:
        completed: dict[str, object] = {}
        step_results: list[StepExecution] = []
        completed_ids: set[str] = set()
        overall = PlanExecutionStatus.SUCCEEDED

        for step in plan.ordered_steps():
            if not set(step.depends_on) <= completed_ids:
                step_results.append(StepExecution(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    status=StepExecutionStatus.BLOCKED,
                    reason="one or more dependencies did not complete successfully",
                ))
                overall = PlanExecutionStatus.FAILED
                continue

            registered = self._registry.get(step.tool_name)
            decision = authorize_tool(
                registered.spec if registered is not None else None,
                authorization,
            )
            if decision.decision is Decision.DENY:
                step_results.append(StepExecution(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    status=StepExecutionStatus.FAILED,
                    reason=decision.reason,
                ))
                overall = PlanExecutionStatus.FAILED
                break
            if decision.decision is Decision.REQUIRE_APPROVAL:
                step_results.append(StepExecution(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    status=StepExecutionStatus.WAITING_FOR_APPROVAL,
                    reason=decision.reason,
                ))
                overall = PlanExecutionStatus.WAITING_FOR_APPROVAL
                break

            assert registered is not None  # ALLOW can only come from a registered tool.
            try:
                arguments = MappingProxyType(deepcopy(dict(step.arguments or {})))
                prior_outputs = MappingProxyType(deepcopy(completed))
                output = registered.handler(arguments, prior_outputs)
            except Exception as exc:
                # Do not persist exception messages: they can contain credentials,
                # private arguments, response bodies, or filesystem paths.
                step_results.append(StepExecution(
                    step_id=step.step_id,
                    tool_name=step.tool_name,
                    status=StepExecutionStatus.FAILED,
                    reason="tool handler raised an exception",
                    error_type=type(exc).__name__,
                ))
                overall = PlanExecutionStatus.FAILED
                break

            completed[step.step_id] = output
            completed_ids.add(step.step_id)
            step_results.append(StepExecution(
                step_id=step.step_id,
                tool_name=step.tool_name,
                status=StepExecutionStatus.SUCCEEDED,
                output=output,
                reason="tool completed",
            ))

        return PlanExecution(
            status=overall,
            steps=tuple(step_results),
            outputs=MappingProxyType(dict(completed)),
        )

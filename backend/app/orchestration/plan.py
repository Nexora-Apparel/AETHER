"""Dependency-aware execution plan validation and scheduling primitives."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence


_MAX_PLAN_STEPS = 100


class PlanValidationError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class PlanStep:
    step_id: str
    tool_name: str
    depends_on: tuple[str, ...] = ()
    arguments: Mapping[str, object] | None = None
    expected_output_schema: Mapping[str, object] | None = None
    required_scopes: frozenset[str] = frozenset()
    rationale: str | None = None

    def __post_init__(self) -> None:
        if not self.step_id.strip():
            raise PlanValidationError("step_id must not be empty")
        if not self.tool_name.strip():
            raise PlanValidationError("tool_name must not be empty")
        if len(self.depends_on) != len(set(self.depends_on)):
            raise PlanValidationError(f"step {self.step_id!r} has duplicate dependencies")
        if self.step_id in self.depends_on:
            raise PlanValidationError(f"step {self.step_id!r} cannot depend on itself")


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    title: str
    steps: tuple[PlanStep, ...]

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise PlanValidationError("plan title must not be empty")
        if not self.steps:
            raise PlanValidationError("plan must contain at least one step")
        if len(self.steps) > _MAX_PLAN_STEPS:
            raise PlanValidationError(f"plan cannot exceed {_MAX_PLAN_STEPS} steps")
        ids = [step.step_id for step in self.steps]
        if len(ids) != len(set(ids)):
            raise PlanValidationError("step identifiers must be unique")
        known = set(ids)
        for step in self.steps:
            missing = set(step.depends_on) - known
            if missing:
                raise PlanValidationError(
                    f"step {step.step_id!r} has unknown dependencies: {', '.join(sorted(missing))}"
                )
        self._topological_order()

    def _topological_order(self) -> tuple[PlanStep, ...]:
        by_id = {step.step_id: step for step in self.steps}
        indegree = {step.step_id: len(step.depends_on) for step in self.steps}
        dependents: dict[str, list[str]] = {step.step_id: [] for step in self.steps}
        for step in self.steps:
            for dependency in step.depends_on:
                dependents[dependency].append(step.step_id)
        ready = [step.step_id for step in self.steps if indegree[step.step_id] == 0]
        ordered: list[PlanStep] = []
        while ready:
            current = ready.pop(0)
            ordered.append(by_id[current])
            for dependent in dependents[current]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    ready.append(dependent)
        if len(ordered) != len(self.steps):
            raise PlanValidationError("plan contains a dependency cycle")
        return tuple(ordered)

    def ordered_steps(self) -> tuple[PlanStep, ...]:
        return self._topological_order()

    def ready_steps(self, completed_step_ids: Sequence[str]) -> tuple[PlanStep, ...]:
        completed = set(completed_step_ids)
        known = {step.step_id for step in self.steps}
        unknown_completed = completed - known
        if unknown_completed:
            raise PlanValidationError(
                f"unknown completed steps: {', '.join(sorted(unknown_completed))}"
            )
        return tuple(
            step for step in self.ordered_steps()
            if step.step_id not in completed and set(step.depends_on) <= completed
        )

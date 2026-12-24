import unittest

from backend.app.orchestration.plan import ExecutionPlan, PlanStep
from backend.app.tools.policy import (
    AuthorizationContext,
    ToolRisk,
    ToolSpec,
)
from backend.app.tools.runtime import (
    LocalPlanRunner,
    PlanExecutionStatus,
    StepExecutionStatus,
    ToolRegistry,
)


class LocalPlanRunnerTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        self.registry.register(
            ToolSpec(
                name="sum",
                description="Add two integer values",
                risk=ToolRisk.READ_ONLY,
                required_scopes=frozenset({"math:read"}),
            ),
            lambda args, previous: args["left"] + args["right"],
        )
        self.runner = LocalPlanRunner(self.registry)

    def test_executes_dependency_order_and_passes_prior_outputs(self):
        self.registry.register(
            ToolSpec(
                name="double",
                description="Double a prior numeric result",
                risk=ToolRisk.READ_ONLY,
                required_scopes=frozenset({"math:read"}),
            ),
            lambda args, previous: previous[args["source_step"]] * 2,
        )
        plan = ExecutionPlan(
            title="Arithmetic",
            steps=(
                PlanStep("second", "double", depends_on=("first",), arguments={"source_step": "first"}),
                PlanStep("first", "sum", arguments={"left": 3, "right": 4}),
            ),
        )
        result = self.runner.run(
            plan,
            authorization=AuthorizationContext(granted_scopes=frozenset({"math:read"})),
        )
        self.assertEqual(result.status, PlanExecutionStatus.SUCCEEDED)
        self.assertEqual(result.outputs["first"], 7)
        self.assertEqual(result.outputs["second"], 14)

    def test_write_action_waits_for_explicit_approval(self):
        calls = []
        self.registry.register(
            ToolSpec(
                name="write_file",
                description="Write a local file",
                risk=ToolRisk.REVERSIBLE_WRITE,
                required_scopes=frozenset({"files:write"}),
            ),
            lambda args, previous: calls.append(args["path"]),
        )
        plan = ExecutionPlan(
            title="Write",
            steps=(PlanStep("write", "write_file", arguments={"path": "notes.txt"}),),
        )
        result = self.runner.run(
            plan,
            authorization=AuthorizationContext(granted_scopes=frozenset({"files:write"})),
        )
        self.assertEqual(result.status, PlanExecutionStatus.WAITING_FOR_APPROVAL)
        self.assertEqual(result.steps[0].status, StepExecutionStatus.WAITING_FOR_APPROVAL)
        self.assertEqual(calls, [])

    def test_approved_write_runs(self):
        calls = []
        self.registry.register(
            ToolSpec(
                name="write_file",
                description="Write a local file",
                risk=ToolRisk.REVERSIBLE_WRITE,
                required_scopes=frozenset({"files:write"}),
            ),
            lambda args, previous: calls.append(args["path"]) or "written",
        )
        plan = ExecutionPlan(
            title="Write",
            steps=(PlanStep("write", "write_file", arguments={"path": "notes.txt"}),),
        )
        result = self.runner.run(
            plan,
            authorization=AuthorizationContext(
                granted_scopes=frozenset({"files:write"}),
                approved_tool_names=frozenset({"write_file"}),
            ),
        )
        self.assertEqual(result.status, PlanExecutionStatus.SUCCEEDED)
        self.assertEqual(calls, ["notes.txt"])

    def test_unknown_tool_is_denied_and_never_called(self):
        plan = ExecutionPlan(
            title="Unknown",
            steps=(PlanStep("unknown", "shell_exec"),),
        )
        result = self.runner.run(plan, authorization=AuthorizationContext())
        self.assertEqual(result.status, PlanExecutionStatus.FAILED)
        self.assertEqual(result.steps[0].status, StepExecutionStatus.FAILED)

    def test_handler_exception_does_not_leak_exception_message(self):
        self.registry.register(
            ToolSpec(
                name="broken",
                description="Always fails",
                risk=ToolRisk.READ_ONLY,
            ),
            lambda args, previous: (_ for _ in ()).throw(RuntimeError("secret-value")),
        )
        plan = ExecutionPlan(
            title="Failure",
            steps=(PlanStep("broken", "broken"),),
        )
        result = self.runner.run(plan, authorization=AuthorizationContext())
        self.assertEqual(result.status, PlanExecutionStatus.FAILED)
        self.assertEqual(result.steps[0].error_type, "RuntimeError")
        self.assertNotIn("secret-value", str(result.steps[0]))

    def test_missing_scope_denies_tool(self):
        plan = ExecutionPlan(
            title="No scope",
            steps=(PlanStep("sum", "sum", arguments={"left": 1, "right": 2}),),
        )
        result = self.runner.run(plan, authorization=AuthorizationContext())
        self.assertEqual(result.status, PlanExecutionStatus.FAILED)
        self.assertIn("permission scopes", result.steps[0].reason)


if __name__ == "__main__":
    unittest.main()

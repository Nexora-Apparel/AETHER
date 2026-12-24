import unittest

from backend.app.orchestration.plan import (
    ExecutionPlan,
    PlanStep,
    PlanValidationError,
)


class ExecutionPlanTests(unittest.TestCase):
    def test_topological_order_respects_dependencies(self):
        plan = ExecutionPlan("Build feature", (
            PlanStep("test", "run_tests", ("build",)),
            PlanStep("build", "build_code"),
            PlanStep("review", "review_diff", ("build",)),
            PlanStep("deploy", "deploy", ("test", "review")),
        ))
        ids = [step.step_id for step in plan.ordered_steps()]
        self.assertLess(ids.index("build"), ids.index("test"))
        self.assertLess(ids.index("build"), ids.index("review"))
        self.assertLess(ids.index("test"), ids.index("deploy"))
        self.assertLess(ids.index("review"), ids.index("deploy"))

    def test_ready_steps_only_include_unblocked_steps(self):
        plan = ExecutionPlan("Research", (
            PlanStep("search", "web_search"),
            PlanStep("read", "open_page", ("search",)),
            PlanStep("summarize", "summarize", ("read",)),
        ))
        self.assertEqual([s.step_id for s in plan.ready_steps(())], ["search"])
        self.assertEqual([s.step_id for s in plan.ready_steps(("search",))], ["read"])
        self.assertEqual(
            [s.step_id for s in plan.ready_steps(("search", "read"))],
            ["summarize"],
        )

    def test_cycle_and_missing_dependency_are_rejected(self):
        with self.assertRaises(PlanValidationError):
            ExecutionPlan("Cycle", (
                PlanStep("a", "tool_a", ("b",)),
                PlanStep("b", "tool_b", ("a",)),
            ))
        with self.assertRaises(PlanValidationError):
            ExecutionPlan("Missing", (PlanStep("a", "tool_a", ("absent",)),))

    def test_duplicate_and_self_dependencies_are_rejected(self):
        with self.assertRaises(PlanValidationError):
            PlanStep("a", "tool", ("b", "b"))
        with self.assertRaises(PlanValidationError):
            PlanStep("a", "tool", ("a",))
        with self.assertRaises(PlanValidationError):
            ExecutionPlan("Duplicate", (
                PlanStep("a", "tool_a"),
                PlanStep("a", "tool_b"),
            ))

    def test_empty_plan_title_and_unknown_completed_steps_are_rejected(self):
        with self.assertRaises(PlanValidationError):
            ExecutionPlan("Empty", ())
        with self.assertRaises(PlanValidationError):
            ExecutionPlan(" ", (PlanStep("a", "tool"),))
        plan = ExecutionPlan("Simple", (PlanStep("a", "tool"),))
        with self.assertRaises(PlanValidationError):
            plan.ready_steps(("not-in-plan",))


if __name__ == "__main__":
    unittest.main()

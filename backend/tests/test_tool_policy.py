import unittest

from backend.app.tools.policy import (
    AuthorizationContext,
    Decision,
    ToolRisk,
    ToolSpec,
    authorize_tool,
)


class ToolPolicyTests(unittest.TestCase):
    def test_registered_read_only_tool_can_run(self):
        tool = ToolSpec("search_docs", "Search local docs", ToolRisk.READ_ONLY)
        self.assertEqual(authorize_tool(tool, AuthorizationContext()).decision, Decision.ALLOW)

    def test_write_requires_explicit_approval(self):
        tool = ToolSpec("edit_file", "Edit a project file", ToolRisk.REVERSIBLE_WRITE)
        self.assertEqual(
            authorize_tool(tool, AuthorizationContext()).decision,
            Decision.REQUIRE_APPROVAL,
        )
        context = AuthorizationContext(approved_tool_names=frozenset({"edit_file"}))
        self.assertEqual(authorize_tool(tool, context).decision, Decision.ALLOW)

    def test_unknown_or_disabled_tool_is_denied(self):
        self.assertEqual(authorize_tool(None, AuthorizationContext()).decision, Decision.DENY)
        tool = ToolSpec("delete_account", "Delete account", ToolRisk.DESTRUCTIVE, enabled=False)
        self.assertEqual(authorize_tool(tool, AuthorizationContext()).decision, Decision.DENY)

    def test_financial_action_never_runs_without_approval(self):
        tool = ToolSpec("transfer", "Transfer funds", ToolRisk.FINANCIAL)
        decision = authorize_tool(tool, AuthorizationContext())
        self.assertEqual(decision.decision, Decision.REQUIRE_APPROVAL)

    def test_missing_scope_denies_even_if_tool_is_approved(self):
        tool = ToolSpec(
            "publish",
            "Publish content",
            ToolRisk.EXTERNAL_SIDE_EFFECT,
            required_scopes=frozenset({"publish"}),
        )
        context = AuthorizationContext(approved_tool_names=frozenset({"publish"}))
        self.assertEqual(authorize_tool(tool, context).decision, Decision.DENY)

    def test_lockdown_overrides_approval(self):
        tool = ToolSpec("write", "Write data", ToolRisk.REVERSIBLE_WRITE)
        context = AuthorizationContext(
            approved_tool_names=frozenset({"write"}),
            emergency_lockdown=True,
        )
        self.assertEqual(authorize_tool(tool, context).decision, Decision.DENY)

    def test_network_requirement_is_enforced(self):
        tool = ToolSpec("web_fetch", "Fetch a page", ToolRisk.READ_ONLY, requires_network=True)
        context = AuthorizationContext(network_available=False)
        self.assertEqual(authorize_tool(tool, context).decision, Decision.DENY)


if __name__ == "__main__":
    unittest.main()

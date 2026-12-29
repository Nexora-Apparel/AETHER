import unittest

from cloudflare.src.self_improvement import (
    evaluate_improvement,
    evaluate_performance,
    validate_patch_path,
)


class SelfImprovementEvaluatorTests(unittest.TestCase):
    def test_performance_score_weights_success_and_deferred(self):
        self.assertEqual(evaluate_performance(3, 1, 0), 0.75)
        self.assertEqual(evaluate_performance(2, 0, 2), 0.625)

    def test_empty_performance_window_has_zero_score(self):
        self.assertEqual(evaluate_performance(0, 0, 0), 0.0)

    def test_improvement_requires_positive_delta_and_no_regression(self):
        self.assertTrue(evaluate_improvement(0.6, 0.8)["accepted"])
        self.assertFalse(evaluate_improvement(0.8, 0.6)["accepted"])
        self.assertFalse(evaluate_improvement(0.6, 0.8, regression=0.1)["accepted"])

    def test_workspace_path_allowlist_rejects_workflows_and_traversal(self):
        self.assertTrue(validate_patch_path("cloudflare/src/example.py"))
        self.assertTrue(validate_patch_path("docs/IMPROVEMENT.md"))
        self.assertFalse(validate_patch_path(".github/workflows/deploy.yml"))
        self.assertFalse(validate_patch_path("cloudflare/src/../../wrangler.toml"))
        self.assertFalse(validate_patch_path("cloudflare/src/.env.production"))

    def test_workspace_rejects_unknown_and_empty_paths(self):
        self.assertFalse(validate_patch_path(""))
        self.assertFalse(validate_patch_path("wrangler.toml"))
        self.assertFalse(validate_patch_path("secrets.txt"))


if __name__ == "__main__":
    unittest.main()



class GitHubWorkspaceTests(unittest.IsolatedAsyncioTestCase):
    async def test_workspace_creates_isolated_branch_commits_file_and_opens_pr(self):
        from cloudflare.src.self_improvement import GitHubWorkspace

        calls = []

        async def transport(method, path, body):
            calls.append((method, path, body))
            if method == "GET" and path == "/repos/Nexora-Apparel/AETHER":
                return {"default_branch": "main"}
            if method == "GET" and path == "/repos/Nexora-Apparel/AETHER/git/ref/heads/main":
                return {"object": {"sha": "base-sha"}}
            if method == "POST" and path == "/repos/Nexora-Apparel/AETHER/git/refs":
                return {"ref": body["ref"]}
            if method == "GET" and path.startswith("/repos/Nexora-Apparel/AETHER/contents/"):
                return {"sha": "existing-file-sha"}
            if method == "PUT" and path == "/repos/Nexora-Apparel/AETHER/contents/cloudflare/src/example.py":
                return {"commit": {"sha": "commit-sha"}}
            if method == "POST" and path == "/repos/Nexora-Apparel/AETHER/pulls":
                return {"number": 123, "html_url": "https://github.com/Nexora-Apparel/AETHER/pull/123"}
            raise AssertionError(f"Unexpected GitHub request: {method} {path}")

        workspace = GitHubWorkspace("test-token-never-logged", transport=transport)
        result = await workspace.create_improvement_pr(
            "cloudflare/src/example.py", "VALUE = 2\n", "Correct a measured edge case."
        )

        self.assertEqual(result["number"], 123)
        self.assertTrue(result["branch"].startswith("agent/self-improve-"))
        self.assertEqual(result["url"], "https://github.com/Nexora-Apparel/AETHER/pull/123")
        ref_call = next(call for call in calls if call[1].endswith("/git/refs"))
        self.assertEqual(ref_call[2]["ref"], "refs/heads/" + result["branch"])
        put_call = next(call for call in calls if call[0] == "PUT")
        self.assertEqual(put_call[2]["branch"], result["branch"])
        self.assertEqual(put_call[2]["sha"], "existing-file-sha")
        pr_call = next(call for call in calls if call[1].endswith("/pulls"))
        self.assertEqual(pr_call[2]["head"], result["branch"])
        self.assertEqual(pr_call[2]["base"], "main")
        self.assertIn("will not be merged or deployed automatically", pr_call[2]["body"])
        self.assertFalse(any("merge" in path or "dispatch" in path for _, path, _ in calls))

    async def test_workspace_rejects_protected_path_before_github_calls(self):
        from cloudflare.src.self_improvement import GitHubWorkspace

        calls = []

        async def transport(method, path, body):
            calls.append((method, path, body))
            return {}

        workspace = GitHubWorkspace("test-token", transport=transport)
        with self.assertRaises(ValueError):
            await workspace.create_improvement_pr(
                ".github/workflows/deploy.yml", "unsafe", "must be rejected"
            )
        self.assertEqual(calls, [])

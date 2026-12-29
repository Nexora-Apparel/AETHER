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

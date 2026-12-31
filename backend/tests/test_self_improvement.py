import unittest

from cloudflare.src.self_improvement import (
    evaluate_improvement,
    evaluate_performance,
    validate_patch_path,
    evaluate_ci_gate,
    is_repository_inspection_request,
    is_self_improvement_request,
    has_regression_test_function,
)


class RepositoryInspectionIntentTests(unittest.TestCase):
    def test_detects_direct_self_inspection_requests(self):
        self.assertTrue(is_repository_inspection_request("Inspect your own source code"))
        self.assertTrue(is_repository_inspection_request("Audit AETHER's repository"))
        self.assertTrue(is_repository_inspection_request("Review the codebase"))

    def test_ignores_unrelated_messages(self):
        self.assertFalse(is_repository_inspection_request("Explain how JWT authentication works"))
        self.assertFalse(is_repository_inspection_request("What can you do?"))


class RegressionTestContentValidationTests(unittest.TestCase):
    def test_accepts_sync_and_async_test_functions(self):
        self.assertTrue(has_regression_test_function("def test_patch():\n    assert True\n"))
        self.assertTrue(has_regression_test_function("async def test_patch():\n    assert True\n"))

    def test_rejects_content_without_a_test_function(self):
        self.assertFalse(has_regression_test_function("def helper():\n    return True\n"))
        self.assertFalse(has_regression_test_function(""))


class SelfImprovementIntentTests(unittest.TestCase):
    def test_detects_explicit_fix_and_implementation_requests(self):
        self.assertTrue(is_self_improvement_request("Fix the broad exception handling you mentioned"))
        self.assertTrue(is_self_improvement_request("Implement those fixes"))
        self.assertTrue(is_self_improvement_request("Can you perform these fixes?"))

    def test_detects_contextual_follow_up_to_a_prior_code_audit(self):
        history = [{"role":"assistant","content":"I found a broad exception handling issue in main.py."}]
        self.assertTrue(is_self_improvement_request("Check if you can properly perform these fixes", history))

    def test_does_not_treat_unrelated_chat_as_a_code_change(self):
        history = [{"role":"assistant","content":"The weather is clear."}]
        self.assertFalse(is_self_improvement_request("What is the weather today?", history))
        self.assertFalse(is_self_improvement_request("How does Python exception handling work?"))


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
        self.assertTrue(validate_patch_path("tests/test_chat_self_improvement_tool.py"))
        self.assertFalse(validate_patch_path(".github/workflows/deploy.yml"))
        self.assertFalse(validate_patch_path("cloudflare/src/../../wrangler.toml"))
        self.assertFalse(validate_patch_path("cloudflare/src/.env.production"))

    def test_workspace_rejects_unknown_and_empty_paths(self):
        self.assertFalse(validate_patch_path(""))
        self.assertFalse(validate_patch_path("wrangler.toml"))
        self.assertFalse(validate_patch_path("secrets.txt"))


class OpenRouterCodingModelTests(unittest.IsolatedAsyncioTestCase):
    async def test_task_specific_qwen_model_override_is_used(self):
        from cloudflare.src.openrouter_runtime import OpenRouterLiveProvider

        class Ledger:
            async def reserve_request(self):
                return True

        class Transport:
            def __init__(self):
                self.body = None
            async def post_json(self, endpoint, headers, body):
                self.body = body
                return 200, {"choices":[{"message":{"content":"{}"}}]}

        transport = Transport()
        provider = OpenRouterLiveProvider("test-key-not-a-secret", Ledger(), transport=transport)
        result = await provider.complete(
            [{"role":"user","content":"test"}], [],
            models=("qwen/qwen-2.5-coder-32b-instruct:free",),
        )
        self.assertIsNotNone(result)
        self.assertEqual(transport.body["model"], "qwen/qwen-2.5-coder-32b-instruct:free")
        self.assertEqual(result.provider, "openrouter")


class RepositoryFileReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_only_validated_utf8_file_from_pinned_ref(self):
        import base64
        from cloudflare.src.self_improvement import GitHubWorkspace, github_blob_sha

        calls = []
        async def transport(method, path, body):
            calls.append((method, path))
            raw = b"VALUE = 7\\n"
            return {
                "type": "file",
                "path": "cloudflare/src/example.py",
                "encoding": "base64",
                "content": base64.b64encode(raw).decode(),
                "sha": github_blob_sha(raw),
            }
        workspace = GitHubWorkspace("read-only-test-token", transport=transport)
        content = await workspace.read_repo_file("cloudflare/src/example.py", ref="a"*40)
        self.assertEqual(content, "VALUE = 7\\n")
        self.assertEqual(calls[0][1], "/repos/Nexora-Apparel/AETHER/contents/cloudflare/src/example.py?ref=" + "a"*40)
    async def test_rejects_paths_outside_repository_allowlist(self):
        from cloudflare.src.self_improvement import GitHubWorkspace
        workspace = GitHubWorkspace("read-only-test-token")
        with self.assertRaises(ValueError):
            await workspace.read_repo_file("../secrets.txt", ref="a"*40)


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
            if method == "GET" and path == "/repos/Nexora-Apparel/AETHER/pulls?state=open&per_page=100":
                return []
            if method == "POST" and path == "/repos/Nexora-Apparel/AETHER/git/refs":
                return {"ref": body["ref"]}
            if method == "GET" and path.startswith("/repos/Nexora-Apparel/AETHER/contents/"):
                return {"sha": "existing-file-sha"}
            if method == "PUT" and path.startswith("/repos/Nexora-Apparel/AETHER/contents/"):
                return {"commit": {"sha": "commit-sha"}}
            if method == "POST" and path == "/repos/Nexora-Apparel/AETHER/pulls":
                return {"number": 123, "html_url": "https://github.com/Nexora-Apparel/AETHER/pull/123"}
            raise AssertionError(f"Unexpected GitHub request: {method} {path}")

        workspace = GitHubWorkspace("test-token-never-logged", transport=transport)
        result = await workspace.create_improvement_pr(
            "cloudflare/src/example.py", "VALUE = 2\n", "Correct a measured edge case.",
            regression_test={"path":"backend/tests/test_self_improvement.py","content":"def test_value():\n    assert VALUE == 2\n"},
        )

        self.assertEqual(result["number"], 123)
        self.assertTrue(result["branch"].startswith("agent/self-improve-"))
        self.assertEqual(result["url"], "https://github.com/Nexora-Apparel/AETHER/pull/123")
        ref_call = next(call for call in calls if call[1].endswith("/git/refs"))
        self.assertEqual(ref_call[2]["ref"], "refs/heads/" + result["branch"])
        put_calls = [call for call in calls if call[0] == "PUT"]
        self.assertEqual(len(put_calls), 2)
        self.assertEqual({call[1].rsplit("/", 1)[-1] for call in put_calls},
                         {"example.py", "test_self_improvement.py"})
        self.assertTrue(all(call[2]["branch"] == result["branch"] for call in put_calls))
        self.assertTrue(all(call[2]["sha"] == "existing-file-sha" for call in put_calls))
        pr_call = next(call for call in calls if call[1].endswith("/pulls"))
        self.assertEqual(pr_call[2]["head"], result["branch"])
        self.assertEqual(pr_call[2]["base"], "main")
        self.assertIn("will not be merged or deployed automatically", pr_call[2]["body"])
        self.assertFalse(any("merge" in path or "dispatch" in path for _, path, _ in calls))

    async def test_chat_inspection_reads_only_sha_verified_first_party_source_files(self):
        import base64
        from cloudflare.src.self_improvement import GitHubWorkspace, github_blob_sha

        calls = []
        async def transport(method, path, body):
            calls.append((method, path))
            if path == "/repos/Nexora-Apparel/AETHER":
                return {"default_branch": "main"}
            if path.endswith("/git/trees/main?recursive=1"):
                return {"tree": [
                    {"type": "blob", "path": "cloudflare/src/main.py"},
                    {"type": "blob", "path": "cloudflare/src/self_improvement.py"},
                    {"type": "blob", "path": ".github/workflows/deploy.yml"},
                ]}
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": "a" * 40}}
            if path.startswith("/repos/Nexora-Apparel/AETHER/contents/"):
                file_path = path.split("/contents/", 1)[1].split("?", 1)[0]
                source = "def verified():\n    try:\n        run()\n    except Exception:\n        pass\n"
                raw = source.encode("utf-8")
                return {
                    "type": "file",
                    "path": file_path,
                    "encoding": "base64",
                    "content": base64.b64encode(raw).decode(),
                    "sha": github_blob_sha(raw),
                }
            raise AssertionError(f"Unexpected GitHub request: {method} {path}")

        workspace = GitHubWorkspace("test-token", transport=transport)
        result = await workspace.inspect_repository_sources()

        self.assertEqual(result["file_count"], 2)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["evidence_status"], "sha_verified_complete")
        self.assertEqual(result["source_commit"], "a" * 40)
        self.assertEqual(result["exception_handler_count"], 2)
        self.assertTrue(all(item["blob_sha"] == github_blob_sha(
            b"def verified():\n    try:\n        run()\n    except Exception:\n        pass\n"
        ) for item in result["files"]))
        self.assertTrue(all("deploy.yml" not in path for _, path in calls))
        self.assertTrue(all("?ref=" + "a" * 40 in path for _, path in calls if "/contents/" in path))

    async def test_chat_inspection_fails_closed_on_blob_sha_mismatch(self):
        import base64
        from cloudflare.src.self_improvement import GitHubWorkspace

        async def transport(method, path, body):
            if path == "/repos/Nexora-Apparel/AETHER":
                return {"default_branch": "main"}
            if path.endswith("/git/trees/main?recursive=1"):
                return {"tree": [
                    {"type": "blob", "path": "cloudflare/src/main.py"},
                    {"type": "blob", "path": "cloudflare/src/self_improvement.py"},
                ]}
            if path.endswith("/git/ref/heads/main"):
                return {"object": {"sha": "b" * 40}}
            if "/contents/" in path:
                file_path = path.split("/contents/", 1)[1].split("?", 1)[0]
                raw = b"VALUE = 1\n"
                return {
                    "type": "file", "path": file_path, "encoding": "base64",
                    "content": base64.b64encode(raw).decode(), "sha": "0" * 40,
                }
            raise AssertionError(f"Unexpected GitHub request: {method} {path}")

        workspace = GitHubWorkspace("test-token", transport=transport)
        with self.assertRaisesRegex(RuntimeError, "repository_file_sha_mismatch"):
            await workspace.inspect_repository_sources()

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


class CIGateTests(unittest.TestCase):
    def test_candidate_ci_requires_same_workflow_main_baseline(self):
        candidate = {"id": 22, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        baseline = {"id": 11, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        result = evaluate_ci_gate(candidate, baseline)
        self.assertEqual(result["status"], "eligible_for_human_review")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["baseline_run_id"], 11)

    def test_failed_candidate_is_rejected(self):
        candidate = {"id": 22, "workflow_id": 7, "status": "completed", "conclusion": "failure"}
        baseline = {"id": 11, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        result = evaluate_ci_gate(candidate, baseline)
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(result["accepted"])

    def test_missing_or_failed_baseline_is_inconclusive(self):
        candidate = {"id": 22, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        self.assertEqual(evaluate_ci_gate(candidate, None)["status"], "inconclusive")
        baseline = {"id": 11, "workflow_id": 7, "status": "completed", "conclusion": "failure"}
        self.assertEqual(evaluate_ci_gate(candidate, baseline)["status"], "inconclusive")

    def test_pending_candidate_is_not_accepted(self):
        candidate = {"id": 22, "workflow_id": 7, "status": "in_progress", "conclusion": None}
        baseline = {"id": 11, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        self.assertEqual(evaluate_ci_gate(candidate, baseline)["status"], "pending")


class CIObservationIngestionTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_candidate_ci_is_persisted_once_against_main_baseline(self):
        from cloudflare.src.self_improvement import GitHubWorkspace

        calls = []
        async def transport(method, path, body):
            calls.append(path)
            if path.endswith("/pulls?state=open&per_page=20"):
                return [{"number": 41, "head": {"ref": "agent/self-improve-test", "sha": "candidate-sha"},
                     "base": {"sha": "main-base-sha"}}]
            if "?branch=main" in path:
                return {"workflow_runs": [
                    {"id": 10, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_sha": "main-base-sha"}
                ]}
            if "?head_sha=main-base-sha" in path:
                return {"workflow_runs": [
                    {"id": 10, "workflow_id": 7, "status": "completed",
                     "conclusion": "success", "head_sha": "main-base-sha", "head_branch": "main",
                     "event": "push"}
                ]}
            if "?head_sha=candidate-sha" in path:
                return {"workflow_runs": [
                    {"id": 22, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_branch": "agent/self-improve-test", "event": "pull_request"}
                ]}
            raise AssertionError(f"Unexpected GitHub path: {path}")

        class FakeRepository:
            def __init__(self):
                self.seen = set()
                self.observations = []
            async def has_ci_observation(self, run_id):
                return str(run_id) in self.seen
            async def record_ci_observation(self, **kwargs):
                self.seen.add(str(kwargs["run_id"]))
                self.observations.append(kwargs)
                return True

        repository = FakeRepository()
        workspace = GitHubWorkspace("test-token", transport=transport)
        first = await workspace.collect_ci_observations(repository)
        second = await workspace.collect_ci_observations(repository)

        self.assertEqual(first["observed"], 1)
        self.assertEqual(second["observed"], 0)
        self.assertEqual(len(repository.observations), 1)
        self.assertEqual(repository.observations[0]["outcome"], "success")
        self.assertEqual(repository.observations[0]["baseline_run_id"], 10)

    async def test_push_run_on_candidate_sha_is_not_accepted_as_pr_ci(self):
        from cloudflare.src.self_improvement import GitHubWorkspace

        async def transport(method, path, body):
            if path.endswith("/pulls?state=open&per_page=20"):
                return [{"number": 42, "head": {"ref": "agent/self-improve-test", "sha": "candidate-sha"},
                         "base": {"sha": "main-base-sha"}}]
            if "?branch=main" in path:
                return {"workflow_runs": []}
            if "?head_sha=main-base-sha" in path:
                return {"workflow_runs": [
                    {"id": 10, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_sha": "main-base-sha", "head_branch": "main", "event": "push"}
                ]}
            if "?head_sha=candidate-sha" in path:
                return {"workflow_runs": [
                    {"id": 23, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_branch": "agent/self-improve-test", "event": "push"}
                ]}
            raise AssertionError(f"Unexpected GitHub path: {path}")

        class FakeRepository:
            async def has_ci_observation(self, run_id):
                return False
            async def record_ci_observation(self, **kwargs):
                raise AssertionError("non-PR CI must not be persisted")

        result = await GitHubWorkspace("test-token", transport=transport).collect_ci_observations(
            FakeRepository()
        )
        self.assertEqual(result["observed"], 0)
        self.assertEqual(result["skipped"], 1)

    async def test_dispatch_run_on_base_sha_is_not_accepted_as_main_baseline(self):
        from cloudflare.src.self_improvement import GitHubWorkspace

        async def transport(method, path, body):
            if path.endswith("/pulls?state=open&per_page=20"):
                return [{"number": 43, "head": {"ref": "agent/self-improve-test", "sha": "candidate-sha"},
                         "base": {"sha": "main-base-sha"}}]
            if "?branch=main" in path:
                return {"workflow_runs": []}
            if "?head_sha=main-base-sha" in path:
                return {"workflow_runs": [
                    {"id": 11, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_sha": "main-base-sha", "head_branch": "main", "event": "workflow_dispatch"}
                ]}
            if "?head_sha=candidate-sha" in path:
                return {"workflow_runs": [
                    {"id": 24, "workflow_id": 7, "status": "completed", "conclusion": "success",
                     "head_branch": "agent/self-improve-test", "event": "pull_request"}
                ]}
            raise AssertionError(f"Unexpected GitHub path: {path}")

        class FakeRepository:
            async def has_ci_observation(self, run_id):
                return False
            async def record_ci_observation(self, **kwargs):
                raise AssertionError("inconclusive CI must not be persisted")

        result = await GitHubWorkspace("test-token", transport=transport).collect_ci_observations(
            FakeRepository()
        )
        self.assertEqual(result["observed"], 0)
        self.assertEqual(result["skipped"], 1)


class DiagnosticGuardrailRegressionTests(unittest.TestCase):
    def test_test_write_allowlist_is_narrow(self):
        self.assertTrue(validate_patch_path("tests/test_diagnostic_evidence.py"))
        self.assertFalse(validate_patch_path("tests/diagnostic_evidence.py"))
        self.assertFalse(validate_patch_path("tests/fixtures/payload.json"))
        self.assertFalse(validate_patch_path("tests/test_secrets.py"))

    def test_ci_baseline_must_match_exact_pr_base_sha(self):
        candidate = {"id": 22, "workflow_id": 7, "status": "completed", "conclusion": "success"}
        unrelated_baseline = {
            "id": 11, "workflow_id": 7, "status": "completed",
            "conclusion": "success", "head_sha": "different-commit",
        }
        result = evaluate_ci_gate(candidate, unrelated_baseline, "expected-base-commit")
        self.assertEqual(result["status"], "inconclusive")
        self.assertFalse(result["accepted"])

        exact_baseline = {
            "id": 12, "workflow_id": 7, "status": "completed",
            "conclusion": "success", "head_sha": "expected-base-commit",
        }
        result = evaluate_ci_gate(candidate, exact_baseline, "expected-base-commit")
        self.assertEqual(result["status"], "eligible_for_human_review")
        self.assertTrue(result["accepted"])


class ImprovementStatusRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_recent_runs_are_bounded_and_sanitized(self):
        from cloudflare.src.self_improvement import D1ImprovementRepository

        class FakeDatabase:
            async def fetch_all(self, sql, params):
                self.limit = params[0]
                return [{
                    "run_id": "r" * 64, "status": "completed", "trigger": "manual",
                    "started_at": "2026-12-30T10:00:00Z", "finished_at": None,
                    "score": 1.4, "summary": "  Completed  safely  ",
                    "branch_name": "agent/self-improve-test", "pr_number": 12,
                    "error_code": "cycle_failed",
                }]

        database = FakeDatabase()
        runs = await D1ImprovementRepository(database).recent_runs(100)
        self.assertEqual(database.limit, 20)
        self.assertEqual(len(runs[0]["run_id"]), 32)
        self.assertEqual(runs[0]["score"], 1.0)
        self.assertEqual(runs[0]["summary"], "Completed safely")
        self.assertIsNone(runs[0]["finished_at"])

    async def test_scheduler_status_returns_safe_defaults_and_bounded_counters(self):
        from cloudflare.src.self_improvement import D1ImprovementRepository

        class FakeDatabase:
            async def fetch_one(self, sql):
                return {"enabled": 1, "next_run_at": "2026-12-31T00:00:00Z",
                        "last_run_at": None, "runs_today": 9, "budget_day": "2026-12-30"}

        status = await D1ImprovementRepository(FakeDatabase()).scheduler_status()
        self.assertTrue(status["enabled"])
        self.assertEqual(status["runs_today"], 1)
        self.assertIsNone(status["last_run_at"])


class ExperienceLessonRetrievalTests(unittest.IsolatedAsyncioTestCase):
    async def test_recent_lessons_returns_bounded_sanitized_context(self):
        from cloudflare.src.self_improvement import D1ImprovementRepository

        class FakeDatabase:
            def __init__(self):
                self.limit = None
            async def fetch_all(self, sql, params):
                self.limit = params[0]
                return [{
                    "category": "reliability",
                    "lesson": "Verify current source before proposing a correction.",
                    "evidence_count": 3,
                    "confidence": 1.4,
                    "updated_at": "2026-12-30T00:00:00Z",
                }]

        database = FakeDatabase()
        lessons = await D1ImprovementRepository(database).recent_lessons(100)
        self.assertEqual(database.limit, 20)
        self.assertEqual(len(lessons), 1)
        self.assertEqual(lessons[0]["evidence_count"], 3)
        self.assertEqual(lessons[0]["confidence"], 0.99)


class DiagnosticEvidenceLedgerTests(unittest.IsolatedAsyncioTestCase):
    async def test_model_findings_are_unverified_and_bound_to_source_commit(self):
        from cloudflare.src.self_improvement import normalize_diagnostic_finding

        commit = "a" * 40
        payload = {
            "source_commit": commit,
            "file_path": "cloudflare/src/self_improvement.py",
            "line_start": 100,
            "line_end": 108,
            "finding_type": "suspected_defect",
            "observed_behavior": "The research cycle omits persisted lessons from its model context.",
            "expected_behavior": "The evaluator should receive and verify stored lessons.",
            "evidence": ["The prompt payload contains performance and source_file but no lesson records."],
            "confidence": 0.8,
            "status": "verified",
        }
        result = normalize_diagnostic_finding(
            payload, commit, "cloudflare/src/self_improvement.py"
        )
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(len(result["fingerprint"]), 64)
        self.assertEqual(result["fingerprint"], normalize_diagnostic_finding(
            payload, commit, "cloudflare/src/self_improvement.py"
        )["fingerprint"])
        with self.assertRaises(ValueError):
            normalize_diagnostic_finding(
                payload, "b" * 40, "cloudflare/src/self_improvement.py"
            )

    async def test_diagnostic_finding_rejects_credential_like_evidence(self):
        from cloudflare.src.self_improvement import normalize_diagnostic_finding

        payload = {
            "source_commit": "a" * 40,
            "file_path": "cloudflare/src/self_improvement.py",
            "line_start": 1,
            "line_end": 1,
            "finding_type": "suspected_defect",
            "observed_behavior": "Observed behavior",
            "expected_behavior": "Expected behavior",
            "evidence": ["Authorization header contained Bearer abcdefghijklmnop"],
            "confidence": 0.5,
        }
        with self.assertRaises(ValueError):
            normalize_diagnostic_finding(
                payload, "a" * 40, "cloudflare/src/self_improvement.py"
            )

    async def test_diagnostic_finding_requires_concrete_evidence(self):
        from cloudflare.src.self_improvement import normalize_diagnostic_finding

        payload = {
            "source_commit": "a" * 40,
            "file_path": "cloudflare/src/self_improvement.py",
            "line_start": 1,
            "line_end": 1,
            "finding_type": "test_gap",
            "observed_behavior": "Observed behavior",
            "expected_behavior": "Expected behavior",
            "evidence": [],
            "confidence": 0.5,
        }
        with self.assertRaises(ValueError):
            normalize_diagnostic_finding(
                payload, "a" * 40, "cloudflare/src/self_improvement.py"
            )

    async def test_diagnostic_finding_is_persisted_as_unverified(self):
        from cloudflare.src.self_improvement import D1ImprovementRepository

        class FakeDatabase:
            def __init__(self):
                self.calls = []
            async def execute(self, sql, params):
                self.calls.append((sql, params))
                return {"meta": {"changes": 1}}

        database = FakeDatabase()
        repository = D1ImprovementRepository(database)
        finding = {
            "finding_id": "f" * 32, "fingerprint": "f" * 64,
            "source_commit": "a" * 40, "file_path": "cloudflare/src/self_improvement.py",
            "line_start": 1, "line_end": 2, "finding_type": "test_gap",
            "observed_behavior": "Observed", "expected_behavior": "Expected",
            "evidence": ["Concrete source evidence"], "confidence": 0.7,
        }
        inserted = await repository.record_diagnostic_finding(finding)
        self.assertTrue(inserted)
        self.assertIn("diagnostic_findings", database.calls[0][0])
        self.assertIn("unverified", database.calls[0][1])



class WishlistDrivenCodingTests(unittest.TestCase):
    def test_scheduled_engine_reads_both_owner_priority_files(self):
        import inspect
        from cloudflare.src.self_improvement import SelfImprovementEngine
        source = inspect.getsource(SelfImprovementEngine.research_and_propose)
        self.assertIn('read_text("WISHLIST.md"', source)
        self.assertIn('read_text("GOALS.md"', source)
        self.assertIn("available_source_test_pairs", source)
        self.assertIn("create_improvement_pr", source)

    def test_only_curated_source_and_test_pairs_are_eligible(self):
        from cloudflare.src.self_improvement import (
            IMPROVEMENT_TARGET_TEST_PAIRS,
            validate_patch_path,
        )
        self.assertGreaterEqual(len(IMPROVEMENT_TARGET_TEST_PAIRS), 6)
        for source_path, test_path in IMPROVEMENT_TARGET_TEST_PAIRS.items():
            self.assertTrue(validate_patch_path(source_path))
            self.assertTrue(validate_patch_path(test_path))
            self.assertTrue(test_path.startswith(("tests/", "backend/tests/")))

    def test_scheduled_self_improvement_keeps_one_daily_cycle_budget(self):
        from cloudflare.src.self_improvement import MAX_DAILY_CYCLES
        self.assertEqual(MAX_DAILY_CYCLES, 1)



class UnifiedPatchApplicationTests(unittest.TestCase):
    def test_applies_context_checked_unified_hunks(self):
        from cloudflare.src.self_improvement import apply_unified_hunks

        source = "alpha = 1\nbeta = 2\n"
        patch = (
            "@@ -1,2 +1,2 @@\n"
            " alpha = 1\n"
            "-beta = 2\n"
            "+beta = 3\n"
        )
        self.assertEqual(
            apply_unified_hunks(source, patch),
            "alpha = 1\nbeta = 3\n",
        )

    def test_rejects_patch_when_context_does_not_match_pinned_source(self):
        from cloudflare.src.self_improvement import apply_unified_hunks

        with self.assertRaises(ValueError):
            apply_unified_hunks(
                "actual = 1\n",
                "@@ -1,1 +1,1 @@\n-wrong = 1\n+actual = 2\n",
            )

    def test_applies_zero_context_insertion_after_existing_line(self):
        from cloudflare.src.self_improvement import apply_unified_hunks

        self.assertEqual(
            apply_unified_hunks(
                "first\nthird\n",
                "@@ -1,0 +2,1 @@\n+second\n",
            ),
            "first\nsecond\nthird\n",
        )


class ImmediateSelfImprovementReservationTests(unittest.IsolatedAsyncioTestCase):
    async def test_manual_cycle_bypasses_schedule_but_keeps_daily_reservation(self):
        from cloudflare.src.self_improvement import SelfImprovementEngine

        class FakeRepository:
            def __init__(self):
                self.force = None
                self.recorded = None
            async def reserve_cycle(self, *, force=False):
                self.force = force
                return True
            async def record_run(self, *args, **kwargs):
                self.recorded = (args, kwargs)

        repository = FakeRepository()
        run_id = await SelfImprovementEngine(repository).begin_cycle(
            "test-token", trigger="manual", force_due=True
        )
        self.assertTrue(run_id)
        self.assertTrue(repository.force)
        self.assertEqual(repository.recorded[0][2], "manual")
        self.assertIn("Owner-triggered", repository.recorded[0][3])

    async def test_manual_cycle_does_not_start_when_daily_slot_is_taken(self):
        from cloudflare.src.self_improvement import SelfImprovementEngine

        class FakeRepository:
            async def reserve_cycle(self, *, force=False):
                self.force = force
                return False

        repository = FakeRepository()
        run_id = await SelfImprovementEngine(repository).begin_cycle(
            "test-token", trigger="manual", force_due=True
        )
        self.assertIsNone(run_id)
        self.assertTrue(repository.force)

    async def test_scheduler_reservation_is_atomic_and_blocks_active_cycles(self):
        from cloudflare.src.self_improvement import D1ImprovementRepository

        class FakeDatabase:
            def __init__(self):
                self.statement = None
                self.params = None
            async def execute(self, statement, params):
                self.statement, self.params = statement, params
                return {"meta": {"changes": 1}}

        database = FakeDatabase()
        result = await D1ImprovementRepository(database).reserve_cycle(force=True)
        self.assertTrue(result)
        self.assertIn("? = 1 OR julianday(next_run_at)", database.statement)
        self.assertIn("NOT EXISTS", database.statement)
        self.assertIn("status = 'running'", database.statement)
        self.assertEqual(database.params[5], 1)
        self.assertEqual(database.params[8], 1)

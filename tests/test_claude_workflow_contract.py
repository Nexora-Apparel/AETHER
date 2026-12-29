from __future__ import annotations

import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ClaudeWorkflowContractTests(unittest.TestCase):
    def test_worker_exposes_authenticated_context_and_encrypted_turn_persistence(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('@app.post("/v1/assistant/context")', source)
        self.assertIn('@app.post("/v1/assistant/turn")', source)
        self.assertIn('@app.post("/v1/assistant/summary")', source)
        self.assertIn("save_memory_for_owner(", source)
        self.assertIn("get_personal_memory_for_owner", source)
        self.assertIn("messages_for_owner", source)
        self.assertIn("save_turn(", source)
        self.assertIn("get_for_owner(", source)

    def test_goals_and_plugins_are_owner_scoped_and_versioned(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('@app.get("/v1/goals")', source)
        self.assertIn('@app.post("/v1/goals/{goal_id}/status")', source)
        self.assertIn("expected_version=payload.expected_version", source)
        self.assertIn('@app.get("/v1/plugins")', source)
        self.assertIn('@app.put("/v1/plugins/{plugin_id}")', source)
        self.assertIn("D1PluginRepository", source)
        self.assertIn("consume_approval(", source)

    def test_claude_tool_calls_are_manifest_gated_and_owner_confirmed(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("toolChoice: \"auto\"", script)
        self.assertIn("parallelToolCalls: false", script)
        self.assertIn("aether_queue_task", script)
        self.assertIn("aether_cancel_task", script)
        self.assertIn("aether_resume_task", script)
        self.assertIn("aether_get_task_result", script)
        self.assertIn("Full instruction:", script)
        self.assertIn("aether_update_goal", script)
        self.assertIn("aether_save_memory", script)
        self.assertIn("aether_update_conversation_summary", script)
        self.assertIn("aether_set_plugin_enabled", script)
        self.assertIn("window.confirm(", script)
        self.assertIn("/v1/plugins/", script)
        self.assertIn("state.changed", script)

    def test_consent_discloses_d1_context_sent_to_puter(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("saved memory, goal progress, task summaries and registered plugin metadata", script)
        self.assertIn("sent to Puter/Claude", script)
        self.assertIn("saved in AETHER's encrypted D1 chat history", script)


    def test_creator_identity_is_access_verified_and_persisted_in_d1(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        profile = (ROOT / "cloudflare/src/creator_profile_repository.py").read_text()
        migration = (ROOT / "cloudflare/migrations/0010_creator_identity.sql").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("creator_authenticated", source)
        self.assertIn("D1CreatorProfileRepository", source)
        self.assertIn("Yusuf Humphrey", profile)
        self.assertIn("assistant_creator_profiles", migration)
        self.assertGreaterEqual(source.count('"owner_authenticated": True'), 2)
        self.assertIn("identity.owner_authenticated === true", script)
        self.assertIn("identity.creator_authenticated === true", script)
        self.assertIn("TRUSTED SERVER IDENTITY", script)
        self.assertIn("repository_inspection", script)
        self.assertIn("You are AETHER, an autonomous AI system.", script)
        self.assertIn("honest, neutral, logical evaluator", script)
        self.assertIn("ACCESS_OWNER_EMAIL", source)
        self.assertIn('"github_pull_request_review": False', source)
        self.assertIn('"goals_catalog_file_write": False', source)
        self.assertIn("This does not grant access to agent branches, repository writes, pull-request review, merging or deployment.", script)
        self.assertIn("is_repository_inspection_request", source)
        self.assertIn('"repository_inspection": repository_inspection', source)
        self.assertIn("goal_progress_read_update", source)

    def test_repository_inspection_surfaces_safe_github_diagnostics(self):
        worker = (ROOT / "cloudflare/src/main.py").read_text()
        workspace = (ROOT / "cloudflare/src/self_improvement.py").read_text()
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("github_http_", workspace)
        self.assertIn("github_http_(\\d{3})", worker)
        self.assertIn("Missing Repo Scope or Permission", worker)
        self.assertIn("GitHub API {status_code}", worker)
        self.assertIn("GitHub inspection temporarily unavailable:", script)
        self.assertIn("repository_inspection.reason", script)
        self.assertIn("Never say you cannot inspect code when excerpts are present.", script)

    def test_chat_repository_inspection_preserves_safe_github_http_diagnostics(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('diagnostic = safe_error.removeprefix("github_http_")', source)
        self.assertIn('read_runtime_binding(env, "AETHER-Cloudflare-GitHub")', source)
        self.assertIn("repository_reader = GitHubWorkspace(github_token)", source)
        self.assertIn('status_code, separator, reason = diagnostic.partition(":")', source)
        self.assertIn('repository_inspection_failure = f"GitHub API {status_code} {detail}"', source)
        self.assertIn('"401": "Bad Credentials"', source)
        self.assertIn('label = "Missing Repo Scope or Permission"', source)
        self.assertIn('"404": "Repository or requested source path not found"', source)
        self.assertIn('"429": "Rate Limited"', source)
        self.assertIn('GitHub inspection failed before a safe HTTP diagnostic was available.', source)

    def test_source_excerpt_refusal_is_retried_and_not_returned_as_access_denial(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        self.assertIn("const sourceFiles = inspection", script)
        self.assertIn("Your previous answer incorrectly refused source inspection.", script)
        self.assertIn("if (sourceFiles.length && isSourceInspectionRefusal(answer))", script)
        self.assertIn("answer = normalizeInspectionAnswer(answer, sourceFiles)", script)
        self.assertNotIn("selected model refused to analyze them after a corrective retry", script)

        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required to execute the browser-side refusal guard")
        start = script.index("  function buildRepositoryInspectionFallback(sourceFiles) {")
        end = script.index("\n  async function requestClaude", start)
        helpers = script[start:end]
        scenario = helpers + """
const files = [{path: "cloudflare/src/main.py", content: "async def assistant_context():\\n    return {\\n        'owner_authenticated': True\\n    }"}];
const refusal = "I cannot inspect my own source code. The environment does not provide the capability to access it.";
const result = normalizeInspectionAnswer(refusal, files);
if (/cannot inspect|does not provide the capability/i.test(result)) throw new Error("Refusal escaped the source-inspection guard");
if (!result.includes("cloudflare/src/main.py") || !result.includes("assistant_context")) throw new Error("Fallback did not analyze the supplied source excerpt");
"""
        completed = subprocess.run([node, "-e", scenario], capture_output=True, text=True, check=False)
        self.assertEqual(completed.returncode, 0, completed.stderr)

    def test_glm_fallback_uses_the_same_creator_identity_and_reasoning_standard(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        profile = (ROOT / "cloudflare/src/creator_profile_repository.py").read_text()
        self.assertIn("verified_creator_system_context(creator_profile)", source)
        self.assertIn("created and owned by {creator_name}", profile)
        self.assertIn("owner_authenticated=true", profile)
        self.assertIn("creator_authenticated=true", profile)
        self.assertIn("honest, neutral, logical evaluator", source)
        self.assertIn('"0010_creator_identity"', source)


    def test_server_chat_normalizes_source_inspection_refusals(self):
        import ast
        source = (ROOT / "cloudflare/src/main.py").read_text()
        tree = ast.parse(source)
        wanted = {"_is_source_inspection_refusal", "_build_repository_inspection_fallback"}
        nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
        self.assertEqual({node.name for node in nodes}, wanted)
        namespace = {"Any": object}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "<inspection-helpers>", "exec"), namespace)
        refusal = ("I cannot inspect my own source code because the system prevents direct access "
                   "for security reasons.")
        original_platform_refusal = (
            "I don't have direct access to inspect my own source code. "
            "The system I run on is designed to prevent such access for security and integrity reasons."
        )
        no_direct_access_refusal = "I don't have access to inspect the repository."
        self.assertTrue(namespace["_is_source_inspection_refusal"](refusal))
        self.assertTrue(namespace["_is_source_inspection_refusal"](original_platform_refusal))
        self.assertTrue(namespace["_is_source_inspection_refusal"](no_direct_access_refusal))
        files = [{"path": "cloudflare/src/main.py",
                  "content": "async def assistant_context():\n    return {\n        'owner_authenticated': True\n    }"}]
        report = namespace["_build_repository_inspection_fallback"](files)
        self.assertIn("cloudflare/src/main.py", report)
        self.assertIn("assistant_context", report)
        self.assertNotIn("cannot inspect", report.casefold())

    def test_owner_startup_preserves_safe_auth_failure_diagnostics(self):
        script = (ROOT / "cloudflare/public/static/app.js").read_text()
        start = script.index("async function start()")
        self.assertIn("catch (error)", script[start:])
        self.assertIn('"AETHER sign-in failed (HTTP " + status', script)
        self.assertIn('"Request reference: " + requestId', script)

    def test_access_jwks_cache_refreshes_after_signing_key_rotation(self):
        source = (ROOT / "cloudflare/src/access.py").read_text()
        self.assertIn("force_refresh: bool = False", source)
        self.assertIn("_load_jwks(issuer, force_refresh=True)", source)
        self.assertIn("Access signing key was not found after JWKS refresh", source)

    def test_self_improvement_failure_records_stage_and_safe_reason(self):
        source = (ROOT / "cloudflare/src/main.py").read_text()
        self.assertIn('failure_code = "cycle_" + cycle_stage[:32] + "_" + error_type', source)
        self.assertIn('improvements.audit(run_id, "cycle_failure", "failed", failure_detail)', source)
        self.assertIn('safe_reason = safe_reason.replace(github_token, "[redacted]")', source)

    def test_workers_ai_proposal_parser_accepts_native_and_compatible_envelopes(self):
        import ast
        import json

        source = (ROOT / "cloudflare/src/self_improvement.py").read_text()
        tree = ast.parse(source)
        node = next(item for item in tree.body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_parse_workers_ai_proposal")
        namespace = {"Any": object, "json": json}
        exec(compile(ast.Module(body=[node], type_ignores=[]),
                     "<workers-ai-proposal-parser>", "exec"), namespace)
        parse = namespace["_parse_workers_ai_proposal"]

        self.assertEqual(
            parse({"response": '{"no_change": true, "rationale": "No safe change"}'}),
            {"no_change": True, "rationale": "No safe change"},
        )
        self.assertEqual(
            parse({"response": {"no_change": True}}),
            {"no_change": True},
        )
        self.assertEqual(
            parse({"choices": [{"message": {"content": '{"no_change": true}'}}]}),
            {"no_change": True},
        )

    def test_headless_worker_still_uses_cloudflare_text_artifact_runner(self):
        source = (ROOT / "cloudflare/src/task_worker.py").read_text()
        self.assertIn("encrypted text artifact", source)
        self.assertIn('MODEL_ID_GENERAL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"', source)
        self.assertIn('MODEL_ID_CODING = "@cf/qwen/qwen2.5-coder-32b-instruct"', source)
        self.assertIn("Workers AI only", source)
        self.assertIn("You do not have access to external websites", source)


    def test_github_html_403_diagnostics_capture_only_bounded_safe_metadata(self):
        import ast
        import re
        source = (ROOT / "cloudflare/src/self_improvement.py").read_text()
        tree = ast.parse(source)
        node = next(item for item in tree.body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_safe_github_response_diagnostics")
        namespace = {"Any": object, "re": re}
        exec(compile(ast.Module(body=[node], type_ignores=[]), "<github-diagnostics>", "exec"),
             namespace)

        class Response:
            status = 403
            url = "https://api.github.com/repos/Nexora-Apparel/AETHER"
            headers = {
                "content-type": "text/html; charset=utf-8",
                "content-length": "1842",
                "server": "cloudflare",
                "cf-ray": "abc123-LHR",
                "x-github-request-id": "REQ_123",
            }

        raw = ("<html><head><title>Access denied Bearer secret-value "
               "ghp_exampletoken123</title></head><body>private body</body></html>")
        result = namespace["_safe_github_response_diagnostics"](Response(), raw)
        joined = ";".join(result)
        self.assertIn("content_type=text/html; charset=utf-8", joined)
        self.assertIn("server=cloudflare", joined)
        self.assertIn("cf_ray=abc123-LHR", joined)
        self.assertIn("content_length=1842", joined)
        self.assertIn("html_title=Access denied Bearer redacted", joined)
        self.assertNotIn("secret-value", joined)
        self.assertNotIn("ghp_exampletoken123", joined)
        self.assertNotIn("private body", joined)
        self.assertLessEqual(len(joined), 700)



    def test_github_rest_requests_include_user_agent_on_authenticated_and_public_reads(self):
        source = (ROOT / "cloudflare/src/self_improvement.py").read_text()
        self.assertEqual(
            source.count('"User-Agent": "AETHER-Cloudflare-Worker"'),
            2,
            "Both authenticated requests and anonymous public-read fallback must identify AETHER",
        )
        self.assertIn('headers["Authorization"] = "Bearer " + self.token', source)
        self.assertIn('"User-Agent": "AETHER-Cloudflare-Worker",\n                "X-GitHub-Api-Version"', source)

if __name__ == "__main__":
    unittest.main()

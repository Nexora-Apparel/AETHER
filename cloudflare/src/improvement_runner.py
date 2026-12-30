"""Shared execution path for scheduled and owner-triggered self-improvement cycles."""
from __future__ import annotations

import re
from typing import Any

from self_improvement import GitHubWorkspace, SelfImprovementEngine


def _safe_reason(value: Any, token: str | None = None) -> str:
    reason = str(value or "no exception detail")
    if token:
        reason = reason.replace(token, "[redacted]")
    reason = re.sub(r"(?i)bearer\\s+\\S+", "Bearer [redacted]", reason)
    reason = re.sub(r"(?i)(?:gh[pousr]_|sk-|or-v1-)[A-Za-z0-9_\\-]+", "[redacted]", reason)
    return re.sub(r"[\\r\\n\\t]+", " ", reason).strip()[:360]


async def execute_improvement_cycle(repository: Any, ai_binding: Any,
                                    github_token: str, *, trigger: str) -> dict[str, Any]:
    """Verify credentials, reserve one daily slot, and run the shared guarded pipeline."""
    if trigger not in {"cron", "manual"}:
        raise ValueError("invalid_improvement_trigger")
    engine = SelfImprovementEngine(repository)
    workspace = GitHubWorkspace(github_token)
    run_id: str | None = None
    stage = "github_credential_verification"
    try:
        await workspace.verify_credentials()
        await repository.audit(
            None, "github_credential", "verified",
            "Dedicated GitHub credential authenticated with repository push access."
        )
        if ai_binding is None:
            return {"started": False, "status": "unavailable", "reason": "ai_binding_unavailable"}
        stage = "cycle_reservation"
        run_id = await engine.begin_cycle(
            github_token, trigger=trigger, force_due=(trigger == "manual")
        )
        if not run_id:
            return {"started": False, "status": "not_started", "reason": "daily_budget_or_active_cycle"}
        stage = "github_ci_read"
        ci_feedback = await workspace.collect_ci_observations(repository)
        await repository.audit(
            run_id, "ci_feedback", "completed",
            f"Observed {ci_feedback['observed']} completed candidate CI runs; skipped {ci_feedback['skipped']} pending or previously recorded runs."
        )
        stage = "performance_evaluation"
        evaluation = await engine.evaluate()
        evaluation["ci_feedback"] = ci_feedback
        stage = "research_and_proposal"
        proposal = await engine.research_and_propose(ai_binding, github_token, evaluation)
        summary = (
            f"30-day performance score {evaluation['score']:.4f}; "
            + ("opened PR #" + str(proposal["number"]) if proposal.get("changed")
               else "no safe code change identified")
        )
        await repository.record_run(
            run_id, "completed", trigger, summary, evaluation["score"],
            branch=proposal.get("branch"), pr_number=proposal.get("number")
        )
        await repository.audit(
            run_id, "github_pr" if proposal.get("changed") else "research",
            "opened" if proposal.get("changed") else "no_change",
            str(proposal.get("rationale", "Research and evaluation completed"))[:500]
        )
        return {
            "started": True, "status": "completed", "trigger": trigger,
            "run_id": run_id, "score": evaluation["score"],
            "proposal_created": bool(proposal.get("changed")),
            "pull_request": proposal.get("number"),
            "summary": summary,
        }
    except Exception as exc:
        safe_reason = _safe_reason(exc, github_token)
        if run_id:
            error_type = type(exc).__name__.lower()[:32]
            error_code = "cycle_" + stage[:32] + "_" + error_type
            detail = f"stage={stage}; type={error_type}; reason={safe_reason or 'unavailable'}"
            try:
                await repository.audit(run_id, "cycle_failure", "failed", detail)
                await repository.record_run(
                    run_id, "failed", trigger, detail, error_code=error_code[:96]
                )
            except Exception:
                pass
        else:
            try:
                await repository.audit(
                    None, "github_credential", "failed",
                    "Dedicated credential verification failed: " + safe_reason[:180]
                )
            except Exception:
                pass
        return {
            "started": run_id is not None, "status": "failed",
            "trigger": trigger, "run_id": run_id,
            "error_code": ("cycle_" + stage[:32] + "_" + type(exc).__name__.lower()[:32])[:96],
        }

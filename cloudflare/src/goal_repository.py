"""Owner-scoped runtime progress for the strategic goals catalog in GOALS.md."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


GOAL_CATALOG = (
    ("natural_conversation", "Natural conversation",
     "Infer intent from ordinary language, resolve follow-ups using active conversation and relevant memory."),
    ("structured_execution", "Structured execution",
     "Create validated, dependency-aware plans with budgets, permissions, deadlines and bounded recovery."),
    ("durable_memory", "Durable memory",
     "Retain useful preferences, decisions, goals and project progress with sensitivity filtering and owner controls."),
    ("background_work", "Reliable background work",
     "Use the durable task queue and worker within explicit execution and free-quota limits."),
    ("safe_plugins", "Safe tools and plugins",
     "Expose typed capabilities through a registry, validate arguments and require approval for high-impact actions."),
    ("project_tracking", "Continuous project tracking",
     "Keep goals, task status, blockers, decisions and verification evidence current."),
    ("user_control", "User control",
     "Provide clear controls for chat history, memory, task cancellation, approvals and account recovery."),
)


class D1GoalRepository:
    def __init__(self, database: Any) -> None:
        self._db = database

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    async def ensure_catalog(self, owner_id: str) -> None:
        now = self._now()
        await self._db.batch([
            ("""INSERT OR IGNORE INTO project_goals
                (owner_id, goal_id, title, description, status, version, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'active', 1, ?, ?)""",
             (owner_id, goal_id, title, description, now, now))
            for goal_id, title, description in GOAL_CATALOG
        ])

    async def list_for_owner(self, owner_id: str) -> list[dict[str, Any]]:
        await self.ensure_catalog(owner_id)
        return await self._db.fetch_all(
            """SELECT goal_id, title, description, status, version, updated_at
               FROM project_goals WHERE owner_id = ?
               ORDER BY goal_id""",
            (owner_id,),
        )

    async def update_status(
        self, owner_id: str, goal_id: str, status: str, expected_version: int,
    ) -> dict[str, Any] | None:
        if status not in {"active", "paused", "completed"}:
            raise ValueError("invalid goal status")
        await self.ensure_catalog(owner_id)
        result = await self._db.execute(
            """UPDATE project_goals
               SET status = ?, version = version + 1, updated_at = ?
               WHERE owner_id = ? AND goal_id = ? AND version = ?""",
            (status, self._now(), owner_id, goal_id, expected_version),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        if not meta.get("changes", 0):
            return None
        return await self._db.fetch_one(
            """SELECT goal_id, title, description, status, version, updated_at
               FROM project_goals WHERE owner_id = ? AND goal_id = ?""",
            (owner_id, goal_id),
        )

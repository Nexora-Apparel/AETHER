"""Owner-scoped AETHER app/project workspace persistence."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any


PROJECT_STATUSES = {"planning", "building", "paused", "launched", "archived"}


class D1ProjectRepository:
    def __init__(self, database: Any) -> None:
        self._db = database

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    async def list_for_owner(self, owner_id: str) -> list[dict[str, Any]]:
        return await self._db.fetch_all(
            """SELECT project_id, title, description, status, version, created_at, updated_at
               FROM creator_projects WHERE owner_id = ?
               ORDER BY updated_at DESC, project_id""",
            (owner_id,),
        )

    async def create(self, owner_id: str, title: str, description: str = "") -> dict[str, Any]:
        clean_title = str(title or "").strip()
        clean_description = str(description or "").strip()
        if not clean_title or len(clean_title) > 120 or len(clean_description) > 3000:
            raise ValueError("invalid_project_fields")
        now = self._now()
        project_id = secrets.token_urlsafe(12)
        await self._db.execute(
            """INSERT INTO creator_projects
               (project_id, owner_id, title, description, status, version, created_at, updated_at)
               VALUES (?, ?, ?, ?, 'planning', 1, ?, ?)""",
            (project_id, owner_id, clean_title, clean_description, now, now),
        )
        return await self._db.fetch_one(
            """SELECT project_id, title, description, status, version, created_at, updated_at
               FROM creator_projects WHERE owner_id = ? AND project_id = ?""",
            (owner_id, project_id),
        )

    async def update(
        self, owner_id: str, project_id: str, title: str, description: str,
        status: str, expected_version: int,
    ) -> dict[str, Any] | None:
        clean_title = str(title or "").strip()
        clean_description = str(description or "").strip()
        if (not clean_title or len(clean_title) > 120 or len(clean_description) > 3000
                or status not in PROJECT_STATUSES):
            raise ValueError("invalid_project_fields")
        result = await self._db.execute(
            """UPDATE creator_projects SET title = ?, description = ?, status = ?,
               version = version + 1, updated_at = ?
               WHERE owner_id = ? AND project_id = ? AND version = ?""",
            (clean_title, clean_description, status, self._now(), owner_id, project_id, expected_version),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        if not meta.get("changes", 0):
            return None
        return await self._db.fetch_one(
            """SELECT project_id, title, description, status, version, created_at, updated_at
               FROM creator_projects WHERE owner_id = ? AND project_id = ?""",
            (owner_id, project_id),
        )

    async def delete(self, owner_id: str, project_id: str) -> bool:
        result = await self._db.execute(
            "DELETE FROM creator_projects WHERE owner_id = ? AND project_id = ?",
            (owner_id, project_id),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

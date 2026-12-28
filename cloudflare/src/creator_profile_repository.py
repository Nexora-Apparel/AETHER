"""D1-backed canonical identity for AETHER and its verified creator."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


ASSISTANT_NAME = "AETHER"
CREATOR_NAME = "Yusuf Humphrey"


class D1CreatorProfileRepository:
    def __init__(self, database: Any) -> None:
        self._db = database

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    async def get_or_create(self, owner_id: str, verified_email: str) -> dict[str, str]:
        email = verified_email.strip().casefold()
        if not owner_id or not email or "@" not in email:
            raise ValueError("a verified owner identity is required")
        now = self._now()
        await self._db.execute(
            """INSERT OR IGNORE INTO assistant_creator_profiles
               (owner_id, assistant_name, creator_name, creator_email, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (owner_id, ASSISTANT_NAME, CREATOR_NAME, email, now, now),
        )
        row = await self._db.fetch_one(
            """SELECT owner_id, assistant_name, creator_name, creator_email
               FROM assistant_creator_profiles WHERE owner_id = ?""",
            (owner_id,),
        )
        if row is None or str(row["creator_email"]).strip().casefold() != email:
            raise ValueError("creator profile does not match the verified Access identity")
        return {
            "assistant_name": str(row["assistant_name"]),
            "creator_name": str(row["creator_name"]),
            "creator_email": str(row["creator_email"]),
        }

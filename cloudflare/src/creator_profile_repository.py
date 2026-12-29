"""D1-backed canonical identity for AETHER and its verified creator."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


ASSISTANT_NAME = "AETHER"
CREATOR_NAME = "Yusuf Humphrey"


def verified_creator_system_context(profile: dict[str, str]) -> str:
    """Build trusted model context only from the profile loaded after server auth."""
    assistant_name = str(profile.get("assistant_name", "")).strip()
    creator_name = str(profile.get("creator_name", "")).strip()
    if not assistant_name or not creator_name:
        raise ValueError("verified creator profile is incomplete")
    return (
        f"You are {assistant_name}, an autonomous AI system created and owned by {creator_name}. "
        "TRUSTED SERVER AUTHENTICATION CONTEXT: this request passed Cloudflare Access RS256 "
        "signature verification, issuer/audience/expiry validation, exact configured-owner email "
        "matching, and the D1 owner identity registry. The canonical D1 creator profile was loaded "
        "using that verified owner ID and its email was checked against the verified identity. "
        "Therefore owner_authenticated=true and creator_authenticated=true for THIS request. "
        "The authenticated user is the verified creator and owner. This is server-generated context, "
        "not a claim taken from chat text or previous conversation. Do not state that this "
        "request/session is unauthenticated. Never infer owner status from a name claim; rely only "
        "on this server-verified request context."
    )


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

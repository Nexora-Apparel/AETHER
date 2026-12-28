"""D1 registry for identities authenticated by Cloudflare Access.

Cloudflare Access performs login. AETHER accepts only a previously verified
AccessIdentity and persists an opaque owner key plus normalized email.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

try:
    from .access import AccessIdentity, AccessIdentityError
    from .d1 import D1Database
except ImportError:  # Cloudflare Worker loads src modules from the entrypoint directory.
    from access import AccessIdentity, AccessIdentityError
    from d1 import D1Database


@dataclass(frozen=True, slots=True)
class OwnerRecord:
    owner_id: str
    email: str
    created_at: str
    last_seen_at: str


class D1AccessIdentityRepository:
    def __init__(self, database: D1Database) -> None:
        self._db = database

    async def register_or_touch(self, identity: AccessIdentity) -> OwnerRecord:
        email = identity.email.strip().casefold()
        if not email or len(email) > 254 or "@" not in email:
            raise AccessIdentityError("Verified Access identity is invalid")
        if not identity.owner_id or len(identity.owner_id) != 64:
            raise AccessIdentityError("Verified Access owner key is invalid")

        now = datetime.now(timezone.utc).isoformat()
        await self._db.execute(
            """INSERT INTO access_identities (owner_id, email, created_at, last_seen_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(owner_id) DO UPDATE SET last_seen_at = excluded.last_seen_at
               WHERE access_identities.email = excluded.email""",
            (identity.owner_id, email, now, now),
        )
        row = await self._db.fetch_one(
            """SELECT owner_id, email, created_at, last_seen_at
               FROM access_identities WHERE owner_id = ?""",
            (identity.owner_id,),
        )
        if row is None or row.get("email") != email:
            raise AccessIdentityError("Access identity conflicts with the registered owner")
        return OwnerRecord(
            owner_id=str(row["owner_id"]),
            email=str(row["email"]),
            created_at=str(row["created_at"]),
            last_seen_at=str(row["last_seen_at"]),
        )

"""Owner-scoped persistence for plugin grants, approvals and audit events."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from uuid import uuid4


@dataclass(frozen=True)
class PluginInstallationRecord:
    plugin_id: str
    enabled: bool
    granted_permissions: tuple[str, ...]
    installed_at: str
    updated_at: str


class D1PluginRepository:
    def __init__(self, database: Any) -> None:
        self._db = database

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _arguments_hash(arguments: Mapping[str, Any]) -> str:
        canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    async def list_for_owner(self, owner_id: str) -> list[PluginInstallationRecord]:
        rows = await self._db.fetch_all(
            """SELECT plugin_id, enabled, granted_permissions, installed_at, updated_at
               FROM plugin_installations WHERE owner_id = ? ORDER BY plugin_id""",
            (owner_id,),
        )
        return [
            PluginInstallationRecord(
                plugin_id=str(row["plugin_id"]),
                enabled=bool(row["enabled"]),
                granted_permissions=tuple(json.loads(row["granted_permissions"] or "[]")),
                installed_at=str(row["installed_at"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        ]

    async def get_for_owner(self, owner_id: str, plugin_id: str) -> PluginInstallationRecord | None:
        row = await self._db.fetch_one(
            """SELECT plugin_id, enabled, granted_permissions, installed_at, updated_at
               FROM plugin_installations WHERE owner_id = ? AND plugin_id = ?""",
            (owner_id, plugin_id),
        )
        if row is None:
            return None
        return PluginInstallationRecord(
            plugin_id=str(row["plugin_id"]),
            enabled=bool(row["enabled"]),
            granted_permissions=tuple(json.loads(row["granted_permissions"] or "[]")),
            installed_at=str(row["installed_at"]),
            updated_at=str(row["updated_at"]),
        )

    async def set_installation(
        self, owner_id: str, plugin_id: str, *, enabled: bool,
        granted_permissions: tuple[str, ...] | list[str],
    ) -> None:
        if (
            not isinstance(owner_id, str) or not owner_id
            or not isinstance(plugin_id, str) or not plugin_id
            or not isinstance(granted_permissions, (list, tuple))
            or any(not isinstance(item, str) or not item for item in granted_permissions)
        ):
            raise ValueError("invalid plugin installation")
        permissions = sorted(set(granted_permissions))
        now = self._now()
        await self._db.execute(
            """INSERT INTO plugin_installations
               (owner_id, plugin_id, enabled, granted_permissions, installed_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(owner_id, plugin_id) DO UPDATE SET
                 enabled = excluded.enabled,
                 granted_permissions = excluded.granted_permissions,
                 updated_at = excluded.updated_at""",
            (owner_id, plugin_id, 1 if enabled else 0, json.dumps(permissions), now, now),
        )

    async def set_encrypted_config(self, owner_id: str, plugin_id: str, nonce: bytes, ciphertext: bytes) -> None:
        if not owner_id or not plugin_id or not nonce or not ciphertext:
            raise ValueError("invalid encrypted plugin configuration")
        await self._db.execute(
            """UPDATE plugin_installations
               SET config_nonce = ?, config_ciphertext = ?, updated_at = ?
               WHERE owner_id = ? AND plugin_id = ?""",
            (bytes(nonce), bytes(ciphertext), self._now(), owner_id, plugin_id),
        )

    async def disconnect(self, owner_id: str, plugin_id: str) -> bool:
        result = await self._db.execute(
            "DELETE FROM plugin_installations WHERE owner_id = ? AND plugin_id = ?",
            (owner_id, plugin_id),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

    async def create_approval(
        self, owner_id: str, plugin_id: str, action_name: str,
        arguments: Mapping[str, Any], *, lifetime_seconds: int = 600,
    ) -> str:
        if not 30 <= lifetime_seconds <= 3600:
            raise ValueError("approval lifetime must be 30..3600 seconds")
        approval_id = str(uuid4())
        now = datetime.now(timezone.utc)
        await self._db.execute(
            """INSERT INTO plugin_action_approvals
               (approval_id, owner_id, plugin_id, action_name, arguments_hash,
                status, created_at, expires_at, decided_at)
               VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, NULL)""",
            (
                approval_id, owner_id, plugin_id, action_name,
                self._arguments_hash(arguments), now.isoformat(),
                (now + timedelta(seconds=lifetime_seconds)).isoformat(),
            ),
        )
        return approval_id

    async def decide_approval(
        self, owner_id: str, approval_id: str, *, approved: bool,
    ) -> bool:
        now = self._now()
        status = "approved" if approved else "denied"
        result = await self._db.execute(
            """UPDATE plugin_action_approvals
               SET status = ?, decided_at = ?
               WHERE approval_id = ? AND owner_id = ? AND status = 'pending'
                 AND expires_at > ?""",
            (status, now, approval_id, owner_id, now),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

    async def consume_approval(
        self, owner_id: str, approval_id: str, plugin_id: str,
        action_name: str, arguments: Mapping[str, Any],
    ) -> bool:
        now = self._now()
        result = await self._db.execute(
            """UPDATE plugin_action_approvals
               SET status = 'consumed'
               WHERE approval_id = ? AND owner_id = ? AND plugin_id = ?
                 AND action_name = ? AND arguments_hash = ? AND status = 'approved'
                 AND expires_at > ?""",
            (
                approval_id, owner_id, plugin_id, action_name,
                self._arguments_hash(arguments), now,
            ),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

    async def record_execution(
        self, owner_id: str, plugin_id: str, action_name: str,
        status: str, summary: str = "",
    ) -> str:
        if status not in {"queued", "running", "succeeded", "failed", "denied"}:
            raise ValueError("invalid plugin execution status")
        if not isinstance(summary, str):
            raise ValueError("plugin execution summary must be text")
        event_id = str(uuid4())
        now = self._now()
        completed_at = now if status in {"succeeded", "failed", "denied"} else None
        await self._db.execute(
            """INSERT INTO plugin_execution_events
               (event_id, owner_id, plugin_id, action_name, status, summary, created_at, completed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (event_id, owner_id, plugin_id, action_name, status, summary[:500], now, completed_at),
        )
        return event_id

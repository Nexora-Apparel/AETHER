"""Encrypted, owner-scoped SQLite memory with explicit model-sharing consent."""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


_NONCE_BYTES = 12
_MAX_CONTENT_BYTES = 65_536
_AAD_PREFIX = b"AETHER:memory:v1:"


class MemoryKind(StrEnum):
    SEMANTIC = "semantic"
    EPISODIC = "episodic"
    PROCEDURAL = "procedural"


class MemorySensitivity(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"


class MemoryError(RuntimeError):
    pass


class MemoryConflict(MemoryError):
    pass


class MemoryIntegrityError(MemoryError):
    pass


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    memory_id: str
    owner_id: str
    kind: MemoryKind
    sensitivity: MemorySensitivity
    title: str
    content: str
    source: str
    provenance: str
    share_with_model: bool
    retention_until: datetime | None
    created_at: datetime
    updated_at: datetime
    version: int


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("memory timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


class SQLiteMemoryRepository:
    """AES-GCM encrypts memory payloads; only owner and routing metadata stay clear."""

    def __init__(self, database_path: str | Path, encryption_key: bytes) -> None:
        if not isinstance(encryption_key, bytes) or len(encryption_key) != 32:
            raise ValueError("memory encryption key must be exactly 32 bytes")
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for encrypted memory")
        database_file = Path(self._path)
        if database_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        database_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Domain-separate the memory key from checkpoint, task-input, and
        # operation-ledger keys even when the same root key is configured.
        memory_key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"AETHER:sqlite-memory:aes-256-gcm:v1",
        ).derive(encryption_key)
        self._cipher = AESGCM(memory_key)
        self._initialize()
        database_file.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            yield connection
            if connection.in_transaction:
                connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS memory_records (
                    memory_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    sensitivity TEXT NOT NULL,
                    share_with_model INTEGER NOT NULL,
                    retention_until TEXT,
                    version INTEGER NOT NULL,
                    nonce BLOB NOT NULL,
                    payload_ciphertext BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memory_owner_kind
                    ON memory_records(owner_id, kind, updated_at DESC);
            """)

    @staticmethod
    def _aad(
        owner_id: str,
        memory_id: str,
        kind: str,
        sensitivity: str,
        share_with_model: int,
        retention_until: str | None,
        version: int,
    ) -> bytes:
        metadata = json.dumps(
            [owner_id, memory_id, kind, sensitivity, share_with_model,
             retention_until, version],
            separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        return _AAD_PREFIX + metadata

    def _encrypt(
        self,
        owner_id: str,
        memory_id: str,
        payload: dict[str, Any],
        *,
        kind: str,
        sensitivity: str,
        share_with_model: bool,
        retention_until: str | None,
        version: int,
    ):
        plaintext = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        if len(plaintext) > _MAX_CONTENT_BYTES:
            raise ValueError("memory payload exceeds the 64 KiB limit")
        nonce = os.urandom(_NONCE_BYTES)
        aad = self._aad(
            owner_id, memory_id, kind, sensitivity, int(share_with_model),
            retention_until, version,
        )
        return nonce, self._cipher.encrypt(nonce, plaintext, aad)

    def _decrypt(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            plaintext = self._cipher.decrypt(
                row["nonce"], row["payload_ciphertext"],
                self._aad(
                    row["owner_id"], row["memory_id"], row["kind"],
                    row["sensitivity"], row["share_with_model"],
                    row["retention_until"], row["version"],
                ),
            )
            payload = json.loads(plaintext.decode("utf-8"))
        except (InvalidTag, UnicodeDecodeError, json.JSONDecodeError, TypeError):
            raise MemoryIntegrityError("memory record failed integrity verification") from None
        if (
            not isinstance(payload, dict)
            or set(payload) != {"title", "content", "source", "provenance"}
            or not all(isinstance(value, str) for value in payload.values())
        ):
            raise MemoryIntegrityError("memory record payload is malformed")
        return payload

    def _to_record(self, row: sqlite3.Row) -> MemoryRecord:
        payload = self._decrypt(row)
        return MemoryRecord(
            memory_id=row["memory_id"],
            owner_id=row["owner_id"],
            kind=MemoryKind(row["kind"]),
            sensitivity=MemorySensitivity(row["sensitivity"]),
            title=payload["title"],
            content=payload["content"],
            source=payload["source"],
            provenance=payload["provenance"],
            share_with_model=bool(row["share_with_model"]),
            retention_until=(
                datetime.fromisoformat(row["retention_until"])
                if row["retention_until"] else None
            ),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            version=row["version"],
        )

    @staticmethod
    def _validate_text(name: str, value: str, maximum: int) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must not be empty")
        if len(value.encode("utf-8")) > maximum:
            raise ValueError(f"{name} exceeds its size limit")
        return value.strip()

    def create(
        self,
        *,
        owner_id: str,
        kind: MemoryKind | str,
        sensitivity: MemorySensitivity | str,
        title: str,
        content: str,
        source: str,
        provenance: str,
        share_with_model: bool = False,
        retention_days: int | None = None,
        now: datetime | None = None,
    ) -> MemoryRecord:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        try:
            memory_kind = MemoryKind(kind)
            memory_sensitivity = MemorySensitivity(sensitivity)
        except ValueError:
            raise ValueError("unsupported memory kind or sensitivity") from None
        if not isinstance(share_with_model, bool):
            raise ValueError("share_with_model must be boolean")
        clean_title = self._validate_text("title", title, 512)
        clean_content = self._validate_text("content", content, _MAX_CONTENT_BYTES)
        clean_source = self._validate_text("source", source, 256)
        clean_provenance = self._validate_text("provenance", provenance, 2048)
        if retention_days is not None and (
            isinstance(retention_days, bool)
            or not isinstance(retention_days, int)
            or not 1 <= retention_days <= 3650
        ):
            raise ValueError("retention_days must be between 1 and 3650")
        current = _utc(now or datetime.now(timezone.utc))
        expires = current + timedelta(days=retention_days) if retention_days else None
        memory_id = str(uuid4())
        payload = {
            "title": clean_title,
            "content": clean_content,
            "source": clean_source,
            "provenance": clean_provenance,
        }
        expires_text = expires.isoformat() if expires else None
        nonce, ciphertext = self._encrypt(
            owner_id, memory_id, payload,
            kind=memory_kind.value,
            sensitivity=memory_sensitivity.value,
            share_with_model=share_with_model,
            retention_until=expires_text,
            version=0,
        )
        with self._connection() as connection:
            connection.execute(
                """INSERT INTO memory_records (
                    memory_id, owner_id, kind, sensitivity, share_with_model,
                    retention_until, version, nonce, payload_ciphertext,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)""",
                (
                    memory_id, owner_id, memory_kind.value, memory_sensitivity.value,
                    int(share_with_model), expires_text,
                    nonce, ciphertext, current.isoformat(), current.isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT * FROM memory_records WHERE memory_id = ?", (memory_id,)
            ).fetchone()
        return self._to_record(row)

    def get(
        self, memory_id: str, *, owner_id: str, now: datetime | None = None
    ) -> MemoryRecord | None:
        current = _utc(now or datetime.now(timezone.utc)).isoformat()
        with self._connection() as connection:
            row = connection.execute(
                """SELECT * FROM memory_records
                   WHERE memory_id = ? AND owner_id = ?
                     AND (retention_until IS NULL OR retention_until > ?)""",
                (memory_id, owner_id, current),
            ).fetchone()
        return self._to_record(row) if row else None

    def list_for_owner(
        self,
        *,
        owner_id: str,
        limit: int = 50,
        offset: int = 0,
        kind: MemoryKind | str | None = None,
        now: datetime | None = None,
    ) -> tuple[MemoryRecord, ...]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("limit must be 1..100 and offset must be non-negative")
        current = _utc(now or datetime.now(timezone.utc)).isoformat()
        query = (
            "SELECT * FROM memory_records WHERE owner_id = ? "
            "AND (retention_until IS NULL OR retention_until > ?)"
        )
        params: list[Any] = [owner_id, current]
        if kind is not None:
            try:
                query += " AND kind = ?"
                params.append(MemoryKind(kind).value)
            except ValueError:
                raise ValueError("unsupported memory kind") from None
        query += " ORDER BY updated_at DESC, memory_id LIMIT ? OFFSET ?"
        params.extend((limit, offset))
        with self._connection() as connection:
            rows = connection.execute(query, params).fetchall()
        return tuple(self._to_record(row) for row in rows)

    def list_for_model(
        self,
        *,
        owner_id: str,
        allowed_sensitivity: tuple[MemorySensitivity | str, ...] = (
            MemorySensitivity.PUBLIC,
        ),
        limit: int = 20,
        now: datetime | None = None,
    ) -> tuple[MemoryRecord, ...]:
        if not 1 <= limit <= 50:
            raise ValueError("limit must be 1..50")
        allowed = []
        for value in allowed_sensitivity:
            try:
                allowed.append(MemorySensitivity(value).value)
            except ValueError:
                raise ValueError("unsupported memory sensitivity") from None
        if not allowed:
            return ()
        current = _utc(now or datetime.now(timezone.utc)).isoformat()
        placeholders = ",".join("?" for _ in allowed)
        with self._connection() as connection:
            rows = connection.execute(
                f"""SELECT * FROM memory_records
                    WHERE owner_id = ? AND share_with_model = 1
                      AND sensitivity IN ({placeholders})
                      AND (retention_until IS NULL OR retention_until > ?)
                    ORDER BY updated_at DESC, memory_id LIMIT ?""",
                (owner_id, *allowed, current, limit),
            ).fetchall()
        return tuple(self._to_record(row) for row in rows)

    def _kind_for_update(self, memory_id: str, owner_id: str) -> str:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT kind FROM memory_records WHERE memory_id = ? AND owner_id = ?",
                (memory_id, owner_id),
            ).fetchone()
        if row is None:
            raise MemoryError("memory record not found for this owner")
        return row["kind"]

    def update(
        self,
        memory_id: str,
        *,
        owner_id: str,
        expected_version: int,
        title: str,
        content: str,
        source: str,
        provenance: str,
        sensitivity: MemorySensitivity | str,
        share_with_model: bool,
        retention_days: int | None,
        now: datetime | None = None,
    ) -> MemoryRecord:
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")
        try:
            memory_sensitivity = MemorySensitivity(sensitivity)
        except ValueError:
            raise ValueError("unsupported memory sensitivity") from None
        if not isinstance(share_with_model, bool):
            raise ValueError("share_with_model must be boolean")
        if retention_days is not None and (
            isinstance(retention_days, bool)
            or not isinstance(retention_days, int)
            or not 1 <= retention_days <= 3650
        ):
            raise ValueError("retention_days must be between 1 and 3650")
        payload = {
            "title": self._validate_text("title", title, 512),
            "content": self._validate_text("content", content, _MAX_CONTENT_BYTES),
            "source": self._validate_text("source", source, 256),
            "provenance": self._validate_text("provenance", provenance, 2048),
        }
        current = _utc(now or datetime.now(timezone.utc))
        expires = current + timedelta(days=retention_days) if retention_days else None
        expires_text = expires.isoformat() if expires else None
        nonce, ciphertext = self._encrypt(
            owner_id, memory_id, payload,
            kind=self._kind_for_update(memory_id, owner_id),
            sensitivity=memory_sensitivity.value,
            share_with_model=share_with_model,
            retention_until=expires_text,
            version=expected_version + 1,
        )
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT version FROM memory_records WHERE memory_id = ? AND owner_id = ?",
                (memory_id, owner_id),
            ).fetchone()
            if row is None:
                raise MemoryError("memory record not found for this owner")
            if row["version"] != expected_version:
                raise MemoryConflict("memory version conflict")
            connection.execute(
                """UPDATE memory_records SET sensitivity = ?, share_with_model = ?,
                   retention_until = ?, version = version + 1, nonce = ?,
                   payload_ciphertext = ?, updated_at = ?
                   WHERE memory_id = ? AND owner_id = ? AND version = ?""",
                (
                    memory_sensitivity.value, int(share_with_model),
                    expires_text, nonce, ciphertext,
                    current.isoformat(), memory_id, owner_id, expected_version,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM memory_records WHERE memory_id = ?", (memory_id,)
            ).fetchone()
        return self._to_record(updated)

    def delete(
        self, memory_id: str, *, owner_id: str, expected_version: int
    ) -> bool:
        if isinstance(expected_version, bool) or not isinstance(expected_version, int) or expected_version < 0:
            raise ValueError("expected_version must be a non-negative integer")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT version FROM memory_records WHERE memory_id = ? AND owner_id = ?",
                (memory_id, owner_id),
            ).fetchone()
            if row is None:
                return False
            if row["version"] != expected_version:
                raise MemoryConflict("memory version conflict")
            connection.execute(
                "DELETE FROM memory_records WHERE memory_id = ? AND owner_id = ?",
                (memory_id, owner_id),
            )
        return True

    def purge_expired(self, *, now: datetime | None = None) -> int:
        current = _utc(now or datetime.now(timezone.utc)).isoformat()
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM memory_records WHERE retention_until IS NOT NULL AND retention_until <= ?",
                (current,),
            )
            return cursor.rowcount

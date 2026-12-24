"""Authenticated encryption for durable agent conversation checkpoints.

Checkpoint payloads are encrypted before they reach SQLite. The 256-bit key is
supplied by the local operator and is never persisted by this repository.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository


_KEY_BYTES = 32
_NONCE_BYTES = 12
_MAX_CHECKPOINT_BYTES = 1_048_576
_AAD_PREFIX = b"AETHER:agent-checkpoint:v1:"


class CheckpointError(RuntimeError):
    pass


class CheckpointVersionConflict(CheckpointError):
    pass


class CheckpointIntegrityError(CheckpointError):
    pass


@dataclass(frozen=True, slots=True)
class CheckpointRecord:
    task_id: str
    version: int
    payload: Mapping[str, Any]
    updated_at: datetime


def decode_checkpoint_key(encoded: str) -> bytes:
    """Decode an unpadded URL-safe base64 256-bit key from local configuration."""
    if not isinstance(encoded, str) or not encoded.strip():
        raise ValueError("AETHER_CHECKPOINT_KEY must be configured")
    try:
        raw = base64.b64decode(
            encoded.strip() + "=" * (-len(encoded.strip()) % 4),
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, ValueError):
        raise ValueError("AETHER_CHECKPOINT_KEY must be URL-safe base64") from None
    if len(raw) != _KEY_BYTES:
        raise ValueError("AETHER_CHECKPOINT_KEY must decode to exactly 32 bytes")
    return raw


def generate_checkpoint_key() -> str:
    """Generate a URL-safe key string; callers must store it outside the database."""
    return base64.urlsafe_b64encode(os.urandom(_KEY_BYTES)).decode("ascii").rstrip("=")


class SQLiteCheckpointRepository:
    """Owner-scoped, single-instance encrypted checkpoint persistence."""

    def __init__(self, database_path: str | Path, encryption_key: bytes) -> None:
        if not isinstance(encryption_key, bytes) or len(encryption_key) != _KEY_BYTES:
            raise ValueError("checkpoint encryption key must be exactly 32 bytes")
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for checkpoints")
        database_file = Path(self._path)
        if database_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        database_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._cipher = AESGCM(encryption_key)
        # Ensure the parent task schema and private database-file permissions exist.
        SQLiteTaskRepository(self._path)
        self._initialize()
        database_file.chmod(0o600)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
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
                CREATE TABLE IF NOT EXISTS agent_checkpoints (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    nonce BLOB NOT NULL,
                    ciphertext BLOB NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_checkpoints_updated
                    ON agent_checkpoints(updated_at);
            """)

    @staticmethod
    def _aad(owner_id: str, task_id: str, version: int) -> bytes:
        return (
            _AAD_PREFIX + owner_id.encode("utf-8") + b":" +
            task_id.encode("utf-8") + b":" + str(version).encode("ascii")
        )

    def save(
        self,
        task_id: str,
        *,
        owner_id: str,
        payload: Mapping[str, Any],
        expected_version: int = 0,
    ) -> CheckpointRecord:
        if not task_id.strip() or not owner_id.strip():
            raise ValueError("task_id and owner_id must not be empty")
        if expected_version < 0:
            raise ValueError("expected_version cannot be negative")
        if not isinstance(payload, Mapping):
            raise ValueError("checkpoint payload must be an object")
        try:
            plaintext = json.dumps(
                dict(payload), ensure_ascii=False, sort_keys=True,
                separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise ValueError("checkpoint payload must contain JSON-compatible values") from None
        if len(plaintext) > _MAX_CHECKPOINT_BYTES:
            raise ValueError("checkpoint payload exceeds the 1 MiB limit")

        updated_at = datetime.now(timezone.utc)
        nonce = os.urandom(_NONCE_BYTES)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT task_id FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if task is None:
                raise CheckpointError("task not found for this owner")
            existing = connection.execute(
                "SELECT version FROM agent_checkpoints WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            current_version = existing["version"] if existing else 0
            if current_version != expected_version:
                raise CheckpointVersionConflict("checkpoint version conflict")
            next_version = current_version + 1
            ciphertext = self._cipher.encrypt(
                nonce, plaintext, self._aad(owner_id, task_id, next_version)
            )
            connection.execute(
                """INSERT INTO agent_checkpoints
                   (task_id, version, nonce, ciphertext, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(task_id) DO UPDATE SET
                     version = excluded.version,
                     nonce = excluded.nonce,
                     ciphertext = excluded.ciphertext,
                     updated_at = excluded.updated_at""",
                (task_id, next_version, nonce, ciphertext, updated_at.isoformat()),
            )
        return CheckpointRecord(task_id, next_version, dict(payload), updated_at)

    def load(self, task_id: str, *, owner_id: str) -> CheckpointRecord | None:
        if not task_id.strip() or not owner_id.strip():
            raise ValueError("task_id and owner_id must not be empty")
        with self._connect() as connection:
            row = connection.execute(
                """SELECT c.version, c.nonce, c.ciphertext, c.updated_at
                   FROM agent_checkpoints c
                   JOIN tasks t ON t.task_id = c.task_id
                   WHERE c.task_id = ? AND t.owner_id = ?""",
                (task_id, owner_id),
            ).fetchone()
        if row is None:
            return None
        try:
            plaintext = self._cipher.decrypt(
                row["nonce"],
                row["ciphertext"],
                self._aad(owner_id, task_id, row["version"]),
            )
            payload = json.loads(plaintext.decode("utf-8"))
        except (InvalidTag, UnicodeDecodeError, json.JSONDecodeError):
            raise CheckpointIntegrityError("checkpoint authentication or decoding failed") from None
        if not isinstance(payload, dict):
            raise CheckpointIntegrityError("checkpoint payload is not an object")
        return CheckpointRecord(
            task_id=task_id,
            version=row["version"],
            payload=payload,
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )

    def delete(self, task_id: str, *, owner_id: str) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                """DELETE FROM agent_checkpoints
                   WHERE task_id = ?
                     AND task_id IN (
                       SELECT task_id FROM tasks WHERE task_id = ? AND owner_id = ?
                     )""",
                (task_id, task_id, owner_id),
            )
        return cursor.rowcount == 1

"""Encrypted durable ledger for external tool operations and crash reconciliation."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository


_NONCE_BYTES = 12
_MAX_RESULT_BYTES = 262_144
_AAD_PREFIX = b"AETHER:tool-operation:v1:"


class ToolOperationStatus(StrEnum):
    STARTED = "started"
    SUCCEEDED = "succeeded"
    UNCERTAIN = "uncertain"
    RETRYABLE = "retryable"


class ToolOperationError(RuntimeError):
    pass


class ToolOperationConflict(ToolOperationError):
    pass


class ToolOperationIntegrityError(ToolOperationError):
    pass


@dataclass(frozen=True, slots=True)
class ToolOperationRecord:
    idempotency_key: str
    task_id: str
    owner_id: str
    tool_name: str
    call_id: str
    arguments_digest: str
    status: ToolOperationStatus
    created_at: datetime
    updated_at: datetime
    result: str | None = None


def _arguments_digest(arguments: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(arguments),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise ValueError("operation arguments must be JSON-compatible") from None
    return hashlib.sha256(encoded).hexdigest()


class SQLiteToolOperationRepository:
    """Owner-scoped operation ledger; result text is encrypted at rest.

    A STARTED record found on a later attempt is conservatively changed to
    UNCERTAIN. The repository never automatically repeats an uncertain write.
    An operator must reconcile it as succeeded or confirmed-not-executed.
    """

    def __init__(self, database_path: str | Path, encryption_key: bytes) -> None:
        if not isinstance(encryption_key, bytes) or len(encryption_key) != 32:
            raise ValueError("operation encryption key must be exactly 32 bytes")
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for operation records")
        database_file = Path(self._path)
        if database_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        database_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._cipher = AESGCM(encryption_key)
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
                CREATE TABLE IF NOT EXISTS tool_operations (
                    idempotency_key TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES tasks(task_id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    call_id TEXT NOT NULL,
                    arguments_digest TEXT NOT NULL,
                    status TEXT NOT NULL,
                    nonce BLOB,
                    result_ciphertext BLOB,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_tool_operations_task
                    ON tool_operations(owner_id, task_id, created_at);
            """)

    @staticmethod
    def _aad(owner_id: str, task_id: str, idempotency_key: str) -> bytes:
        return (
            _AAD_PREFIX + owner_id.encode("utf-8") + b":"
            + task_id.encode("utf-8") + b":"
            + idempotency_key.encode("utf-8")
        )

    def _decrypt(self, row: sqlite3.Row) -> str | None:
        if row["result_ciphertext"] is None:
            return None
        try:
            plaintext = self._cipher.decrypt(
                row["nonce"],
                row["result_ciphertext"],
                self._aad(row["owner_id"], row["task_id"], row["idempotency_key"]),
            )
            return plaintext.decode("utf-8")
        except (InvalidTag, UnicodeDecodeError):
            raise ToolOperationIntegrityError("stored operation result failed integrity validation") from None

    @staticmethod
    def _to_record(row: sqlite3.Row, result: str | None = None) -> ToolOperationRecord:
        return ToolOperationRecord(
            idempotency_key=row["idempotency_key"],
            task_id=row["task_id"],
            owner_id=row["owner_id"],
            tool_name=row["tool_name"],
            call_id=row["call_id"],
            arguments_digest=row["arguments_digest"],
            status=ToolOperationStatus(row["status"]),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            result=result,
        )

    def lookup(
        self,
        idempotency_key: str,
        *,
        task_id: str,
        owner_id: str,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        now: datetime | None = None,
    ) -> ToolOperationRecord | None:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        digest = _arguments_digest(arguments)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is None:
                return None
            if (
                row["task_id"] != task_id
                or row["owner_id"] != owner_id
                or row["tool_name"] != tool_name
                or row["call_id"] != call_id
                or row["arguments_digest"] != digest
            ):
                raise ToolOperationConflict("idempotency key is bound to a different tool operation")
            if row["status"] == ToolOperationStatus.STARTED.value:
                connection.execute(
                    "UPDATE tool_operations SET status = ?, updated_at = ? WHERE idempotency_key = ?",
                    (ToolOperationStatus.UNCERTAIN.value, current.isoformat(), idempotency_key),
                )
                row = connection.execute(
                    "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
            result = self._decrypt(row)
        return self._to_record(row, result)

    def begin(
        self,
        idempotency_key: str,
        *,
        task_id: str,
        owner_id: str,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
        now: datetime | None = None,
    ) -> ToolOperationRecord:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        if not all((idempotency_key.strip(), task_id.strip(), owner_id.strip(), tool_name.strip(), call_id.strip())):
            raise ValueError("operation identity fields must not be empty")
        digest = _arguments_digest(arguments)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT task_id FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if task is None:
                raise ToolOperationError("task not found for this owner")
            existing = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if (
                    existing["task_id"] != task_id
                    or existing["owner_id"] != owner_id
                    or existing["tool_name"] != tool_name
                    or existing["call_id"] != call_id
                    or existing["arguments_digest"] != digest
                ):
                    raise ToolOperationConflict("idempotency key is bound to a different tool operation")
                if existing["status"] != ToolOperationStatus.RETRYABLE.value:
                    raise ToolOperationConflict("operation is already recorded and cannot be started again")
                connection.execute(
                    """UPDATE tool_operations
                       SET status = ?, nonce = NULL, result_ciphertext = NULL, updated_at = ?
                       WHERE idempotency_key = ? AND status = ?""",
                    (
                        ToolOperationStatus.STARTED.value, current.isoformat(),
                        idempotency_key, ToolOperationStatus.RETRYABLE.value,
                    ),
                )
            else:
                connection.execute(
                    """INSERT INTO tool_operations
                       (idempotency_key, task_id, owner_id, tool_name, call_id,
                        arguments_digest, status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        idempotency_key, task_id, owner_id, tool_name, call_id,
                        digest, ToolOperationStatus.STARTED.value,
                        current.isoformat(), current.isoformat(),
                    ),
                )
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._to_record(row)

    def complete(
        self,
        idempotency_key: str,
        result: str,
        *,
        owner_id: str,
        expected_task_version: int | None = None,
        now: datetime | None = None,
    ) -> ToolOperationRecord:
        if not isinstance(result, str):
            raise ValueError("operation result must be text")
        plaintext = result.encode("utf-8")
        if len(plaintext) > _MAX_RESULT_BYTES:
            raise ValueError("operation result exceeds the 256 KiB limit")
        current = now or datetime.now(timezone.utc)
        nonce = os.urandom(_NONCE_BYTES)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ? AND owner_id = ?",
                (idempotency_key, owner_id),
            ).fetchone()
            if row is None:
                raise ToolOperationError("operation not found for this owner")
            if row["status"] != ToolOperationStatus.STARTED.value:
                raise ToolOperationConflict("only a started operation can be completed")
            ciphertext = self._cipher.encrypt(
                nonce, plaintext,
                self._aad(owner_id, row["task_id"], idempotency_key),
            )
            connection.execute(
                """UPDATE tool_operations
                   SET status = ?, nonce = ?, result_ciphertext = ?, updated_at = ?
                   WHERE idempotency_key = ? AND owner_id = ? AND status = ?""",
                (
                    ToolOperationStatus.SUCCEEDED.value, nonce, ciphertext,
                    current.isoformat(), idempotency_key, owner_id,
                    ToolOperationStatus.STARTED.value,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._to_record(updated, result)

    def mark_uncertain(
        self,
        idempotency_key: str,
        *,
        owner_id: str,
        now: datetime | None = None,
    ) -> ToolOperationRecord:
        current = now or datetime.now(timezone.utc)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """UPDATE tool_operations SET status = ?, updated_at = ?
                   WHERE idempotency_key = ? AND owner_id = ? AND status = ?""",
                (
                    ToolOperationStatus.UNCERTAIN.value, current.isoformat(),
                    idempotency_key, owner_id, ToolOperationStatus.STARTED.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ToolOperationConflict("operation is not in a started state")
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._to_record(row)

    @staticmethod
    def _assert_task_reconcilable(
        connection: sqlite3.Connection,
        task_id: str,
        owner_id: str,
        expected_task_version: int,
    ) -> None:
        task = connection.execute(
            "SELECT status, version FROM tasks WHERE task_id = ? AND owner_id = ?",
            (task_id, owner_id),
        ).fetchone()
        if task is None:
            raise ToolOperationError("task not found for this owner")
        if (
            task["status"] not in {"waiting_for_resource", "paused"}
            or task["version"] != expected_task_version
        ):
            raise ToolOperationConflict(
                "task status or version changed; reload before reconciliation"
            )

    def reconcile_succeeded(
        self,
        idempotency_key: str,
        result: str,
        *,
        owner_id: str,
        expected_task_version: int,
        now: datetime | None = None,
    ) -> ToolOperationRecord:
        if (
            isinstance(expected_task_version, bool)
            or not isinstance(expected_task_version, int)
            or expected_task_version < 0
        ):
            raise ValueError("expected_task_version must be a non-negative integer")
        if not isinstance(result, str):
            raise ValueError("reconciled result must be text")
        plaintext = result.encode("utf-8")
        if len(plaintext) > _MAX_RESULT_BYTES:
            raise ValueError("reconciled result exceeds the 256 KiB limit")
        current = now or datetime.now(timezone.utc)
        nonce = os.urandom(_NONCE_BYTES)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ? AND owner_id = ?",
                (idempotency_key, owner_id),
            ).fetchone()
            if row is None:
                raise ToolOperationError("operation not found for this owner")
            self._assert_task_reconcilable(
                connection, row["task_id"], owner_id, expected_task_version
            )
            if row["status"] not in {
                ToolOperationStatus.STARTED.value, ToolOperationStatus.UNCERTAIN.value,
            }:
                raise ToolOperationConflict("operation cannot be reconciled as succeeded")
            ciphertext = self._cipher.encrypt(
                nonce, plaintext,
                self._aad(owner_id, row["task_id"], idempotency_key),
            )
            connection.execute(
                """UPDATE tool_operations
                   SET status = ?, nonce = ?, result_ciphertext = ?, updated_at = ?
                   WHERE idempotency_key = ? AND owner_id = ?""",
                (
                    ToolOperationStatus.SUCCEEDED.value, nonce, ciphertext,
                    current.isoformat(), idempotency_key, owner_id,
                ),
            )
            updated = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._to_record(updated, result)

    def reconcile_not_executed(
        self,
        idempotency_key: str,
        *,
        owner_id: str,
        expected_task_version: int,
        now: datetime | None = None,
    ) -> ToolOperationRecord:
        if (
            isinstance(expected_task_version, bool)
            or not isinstance(expected_task_version, int)
            or expected_task_version < 0
        ):
            raise ValueError("expected_task_version must be a non-negative integer")
        current = now or datetime.now(timezone.utc)
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            operation = connection.execute(
                    "SELECT task_id FROM tool_operations WHERE idempotency_key = ? AND owner_id = ?",
                    (idempotency_key, owner_id),
                ).fetchone()
            if operation is None:
                raise ToolOperationError("operation not found for this owner")
            self._assert_task_reconcilable(
                connection, operation["task_id"], owner_id, expected_task_version
            )
            cursor = connection.execute(
                """UPDATE tool_operations
                   SET status = ?, nonce = NULL, result_ciphertext = NULL, updated_at = ?
                   WHERE idempotency_key = ? AND owner_id = ?
                     AND status IN (?, ?)""",
                (
                    ToolOperationStatus.RETRYABLE.value, current.isoformat(),
                    idempotency_key, owner_id,
                    ToolOperationStatus.STARTED.value,
                    ToolOperationStatus.UNCERTAIN.value,
                ),
            )
            if cursor.rowcount != 1:
                raise ToolOperationConflict("operation cannot be reconciled as not executed")
            row = connection.execute(
                "SELECT * FROM tool_operations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._to_record(row)

    @staticmethod
    def matches_call(
        record: ToolOperationRecord,
        *,
        tool_name: str,
        call_id: str,
        arguments: Mapping[str, Any],
    ) -> bool:
        """Verify a stored operation against the exact encrypted checkpoint call."""
        try:
            digest = _arguments_digest(arguments)
        except ValueError:
            return False
        return (
            record.tool_name == tool_name
            and record.call_id == call_id
            and record.arguments_digest == digest
        )

    def list_for_task(self, task_id: str, *, owner_id: str) -> tuple[ToolOperationRecord, ...]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT * FROM tool_operations
                   WHERE task_id = ? AND owner_id = ?
                   ORDER BY created_at, idempotency_key""",
                (task_id, owner_id),
            ).fetchall()
        return tuple(
            self._to_record(row, self._decrypt(row))
            for row in rows
        )

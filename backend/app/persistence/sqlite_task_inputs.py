"""Encrypted owner-scoped task instructions stored separately from task titles."""
from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository


_NONCE_BYTES = 12
_MAX_INSTRUCTION_BYTES = 16_384
_AAD_PREFIX = b"AETHER:task-input:v1:"


class TaskInputError(RuntimeError):
    pass


class TaskInputConflict(TaskInputError):
    pass


class TaskInputIntegrityError(TaskInputError):
    pass


class SQLiteTaskInputRepository:
    """Stores the full task instruction encrypted; task titles remain list metadata."""

    def __init__(self, database_path: str | Path, encryption_key: bytes) -> None:
        if not isinstance(encryption_key, bytes) or len(encryption_key) != 32:
            raise ValueError("task input encryption key must be exactly 32 bytes")
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for encrypted task input")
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
                CREATE TABLE IF NOT EXISTS task_inputs (
                    task_id TEXT PRIMARY KEY REFERENCES tasks(task_id) ON DELETE CASCADE,
                    owner_id TEXT NOT NULL,
                    nonce BLOB NOT NULL,
                    instruction_ciphertext BLOB NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_task_inputs_owner
                    ON task_inputs(owner_id, task_id);
            """)

    @staticmethod
    def _aad(owner_id: str, task_id: str) -> bytes:
        return _AAD_PREFIX + owner_id.encode("utf-8") + b":" + task_id.encode("utf-8")

    def save(
        self,
        task_id: str,
        instruction: str,
        *,
        owner_id: str,
        now: datetime | None = None,
    ) -> None:
        if not task_id.strip() or not owner_id.strip():
            raise ValueError("task_id and owner_id must not be empty")
        if not isinstance(instruction, str) or not instruction.strip():
            raise ValueError("task instruction must not be empty")
        plaintext = instruction.strip().encode("utf-8")
        if len(plaintext) > _MAX_INSTRUCTION_BYTES:
            raise ValueError("task instruction exceeds the 16 KiB limit")
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = self._cipher.encrypt(
            nonce, plaintext, self._aad(owner_id, task_id)
        )
        created = now or datetime.now(timezone.utc)
        if created.tzinfo is None or created.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            task = connection.execute(
                "SELECT 1 FROM tasks WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
            if task is None:
                raise TaskInputError("task not found for this owner")
            try:
                connection.execute(
                    """INSERT INTO task_inputs
                       (task_id, owner_id, nonce, instruction_ciphertext, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (task_id, owner_id, nonce, ciphertext, created.isoformat()),
                )
            except sqlite3.IntegrityError:
                raise TaskInputConflict("task instruction already exists") from None

    def get(self, task_id: str, *, owner_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM task_inputs WHERE task_id = ? AND owner_id = ?",
                (task_id, owner_id),
            ).fetchone()
        if row is None:
            return None
        try:
            plaintext = self._cipher.decrypt(
                row["nonce"],
                row["instruction_ciphertext"],
                self._aad(row["owner_id"], row["task_id"]),
            )
            instruction = plaintext.decode("utf-8")
        except (InvalidTag, UnicodeDecodeError, TypeError):
            raise TaskInputIntegrityError(
                "task instruction failed integrity verification"
            ) from None
        if not instruction.strip():
            raise TaskInputIntegrityError("task instruction is empty")
        return instruction

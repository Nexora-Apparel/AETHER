"""SQLite persistence for opaque refresh/session tokens.

Only token digests are stored. Raw tokens are returned once at issuance and
must be delivered over TLS. The owner_id must come from authenticated server
context, never an untrusted request field.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.identity.sessions import (
    IssuedSessionToken,
    digest_session_token,
    issue_session_token,
)


@dataclass(frozen=True, slots=True)
class SessionRecord:
    session_id: str
    owner_id: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    replaced_by_session_id: str | None


class SQLiteSessionRepository:
    def __init__(self, database_path: str | Path) -> None:
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for session persistence")
        db_file = Path(self._path)
        if db_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        db_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    token_digest TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    replaced_by_session_id TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_owner
                    ON sessions(owner_id, created_at DESC);
            """)
        db_file.chmod(0o600)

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

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    def create(
        self,
        *,
        owner_id: str,
        ttl: timedelta,
        now: datetime | None = None,
    ) -> IssuedSessionToken:
        if not owner_id.strip():
            raise ValueError("owner_id must not be empty")
        issued = issue_session_token(ttl=ttl, now=now)
        with self._connection() as connection:
            connection.execute(
                """INSERT INTO sessions
                   (session_id, owner_id, token_digest, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    issued.token_id, owner_id, issued.token_digest,
                    issued.created_at.isoformat(), issued.expires_at.isoformat(),
                ),
            )
        return issued

    def verify(
        self,
        raw_token: str,
        *,
        now: datetime | None = None,
    ) -> SessionRecord | None:
        try:
            digest = digest_session_token(raw_token)
        except (TypeError, ValueError):
            return None
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM sessions WHERE token_digest = ?",
                (digest,),
            ).fetchone()
        if row is None or row["revoked_at"] is not None:
            return None
        expires = datetime.fromisoformat(row["expires_at"])
        if current >= expires:
            return None
        return self._to_record(row)

    def rotate(
        self,
        raw_token: str,
        *,
        ttl: timedelta,
        now: datetime | None = None,
    ) -> IssuedSessionToken | None:
        try:
            digest = digest_session_token(raw_token)
        except (TypeError, ValueError):
            return None
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        issued = issue_session_token(ttl=ttl, now=current)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM sessions WHERE token_digest = ?",
                (digest,),
            ).fetchone()
            if row is None or row["revoked_at"] is not None:
                connection.rollback()
                return None
            if current >= datetime.fromisoformat(row["expires_at"]):
                connection.rollback()
                return None
            connection.execute(
                """INSERT INTO sessions
                   (session_id, owner_id, token_digest, created_at, expires_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    issued.token_id, row["owner_id"], issued.token_digest,
                    issued.created_at.isoformat(), issued.expires_at.isoformat(),
                ),
            )
            connection.execute(
                """UPDATE sessions SET revoked_at = ?, replaced_by_session_id = ?
                   WHERE session_id = ? AND revoked_at IS NULL""",
                (current.isoformat(), issued.token_id, row["session_id"]),
            )
        return issued

    def revoke(self, session_id: str, *, owner_id: str, now: datetime | None = None) -> bool:
        if not owner_id.strip():
            return False
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE sessions SET revoked_at = ?
                   WHERE session_id = ? AND owner_id = ? AND revoked_at IS NULL""",
                (current.isoformat(), session_id, owner_id),
            )
        return cursor.rowcount == 1

    def revoke_all(self, owner_id: str, *, now: datetime | None = None) -> int:
        if not owner_id.strip():
            return 0
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connect() as connection:
            cursor = connection.execute(
                """UPDATE sessions SET revoked_at = ?
                   WHERE owner_id = ? AND revoked_at IS NULL""",
                (current.isoformat(), owner_id),
            )
        return cursor.rowcount

    @staticmethod
    def _to_record(row: sqlite3.Row) -> SessionRecord:
        return SessionRecord(
            session_id=row["session_id"],
            owner_id=row["owner_id"],
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            revoked_at=(
                datetime.fromisoformat(row["revoked_at"])
                if row["revoked_at"] else None
            ),
            replaced_by_session_id=row["replaced_by_session_id"],
        )

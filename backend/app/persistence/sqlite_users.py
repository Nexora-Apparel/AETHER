"""Local SQLite user repository for the single-user development backend.

Email verification, recovery, login throttling, and public registration endpoints
are intentionally not exposed by this persistence primitive.
"""
from __future__ import annotations

import sqlite3
import secrets
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from backend.app.identity.passwords import hash_password, verify_password


@dataclass(frozen=True, slots=True)
class UserRecord:
    user_id: str
    email: str
    created_at: datetime
    disabled_at: datetime | None = None


class SQLiteUserRepository:
    def __init__(self, database_path: str | Path) -> None:
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database for user persistence")
        db_file = Path(self._path)
        if db_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        db_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    password_digest TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    disabled_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);
            """)
        db_file.chmod(0o600)
        # A random dummy verifier equalizes the expensive scrypt operation for
        # unknown-email and wrong-password authentication attempts.
        self._dummy_digest = hash_password(secrets.token_urlsafe(32))

    @contextmanager
    def _connection(self):
        connection = sqlite3.connect(self._path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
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

    @staticmethod
    def normalize_email(email: str) -> str:
        if not isinstance(email, str):
            raise ValueError("email must be a string")
        normalized = email.strip().casefold()
        if len(normalized) > 254 or normalized.count("@") != 1:
            raise ValueError("email address is invalid")
        local, domain = normalized.split("@", 1)
        if not local or not domain or "." not in domain or any(ch.isspace() for ch in normalized):
            raise ValueError("email address is invalid")
        return normalized

    def create_user(self, email: str, password: str) -> UserRecord:
        normalized = self.normalize_email(email)
        digest = hash_password(password)
        now = datetime.now(timezone.utc)
        user_id = str(uuid4())
        try:
            with self._connection() as connection:
                connection.execute(
                    """INSERT INTO users (user_id, email, password_digest, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (user_id, normalized, digest, now.isoformat()),
                )
        except sqlite3.IntegrityError:
            raise ValueError("email address is already registered") from None
        return UserRecord(user_id, normalized, now)

    def authenticate(self, email: str, password: str) -> UserRecord | None:
        try:
            normalized = self.normalize_email(email)
        except (TypeError, ValueError):
            # Keep the expensive verifier path for malformed/unknown identities.
            verify_password(password, self._dummy_digest)
            return None
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE email = ?",
                (normalized,),
            ).fetchone()
        digest = row["password_digest"] if row is not None else self._dummy_digest
        valid = verify_password(password, digest)
        if row is None or not valid or row["disabled_at"] is not None:
            return None
        return self._to_record(row)

    def get_by_id(self, user_id: str) -> UserRecord | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return self._to_record(row) if row is not None else None

    def disable_user(self, user_id: str, *, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE users SET disabled_at = ? WHERE user_id = ? AND disabled_at IS NULL",
                (current.isoformat(), user_id),
            )
        return cursor.rowcount == 1

    @staticmethod
    def _to_record(row: sqlite3.Row) -> UserRecord:
        return UserRecord(
            user_id=row["user_id"],
            email=row["email"],
            created_at=datetime.fromisoformat(row["created_at"]),
            disabled_at=(
                datetime.fromisoformat(row["disabled_at"])
                if row["disabled_at"] else None
            ),
        )

"""Local SQLite user repository for the single-user development backend.

This persistence primitive includes bounded login throttling and one-time
recovery codes. Email verification and public registration remain separate concerns.
"""
from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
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
    def __init__(
        self,
        database_path: str | Path,
        *,
        max_failed_attempts: int = 5,
        lockout_duration: timedelta = timedelta(minutes=15),
        max_ip_failed_attempts: int = 20,
        ip_lockout_duration: timedelta = timedelta(minutes=5),
        max_recovery_attempts: int = 10,
        recovery_lockout_duration: timedelta = timedelta(hours=1),
    ) -> None:
        if (max_failed_attempts < 1 or lockout_duration.total_seconds() <= 0
                or max_ip_failed_attempts < 1 or ip_lockout_duration.total_seconds() <= 0
                or max_recovery_attempts < 1 or recovery_lockout_duration.total_seconds() <= 0):
            raise ValueError("authentication throttle settings must be positive")
        self._path = str(database_path)
        self._max_failed_attempts = max_failed_attempts
        self._lockout_duration = lockout_duration
        self._max_ip_failed_attempts = max_ip_failed_attempts
        self._ip_lockout_duration = ip_lockout_duration
        self._max_recovery_attempts = max_recovery_attempts
        self._recovery_lockout_duration = recovery_lockout_duration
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
                CREATE TABLE IF NOT EXISTS login_attempts (
                    identity_hash TEXT PRIMARY KEY,
                    failed_attempts INTEGER NOT NULL,
                    locked_until TEXT
                );
                CREATE TABLE IF NOT EXISTS recovery_codes (
                    code_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    code_digest TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    used_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_recovery_codes_user
                    ON recovery_codes(user_id, used_at);
                CREATE TABLE IF NOT EXISTS recovery_attempts (
                    ip_hash TEXT PRIMARY KEY,
                    failed_attempts INTEGER NOT NULL,
                    locked_until TEXT
                );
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
        # A random dummy verifier equalizes expensive scrypt work for unknown
        # identities and wrong-password attempts.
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

    def bootstrap_first_user(
        self,
        email: str,
        password: str,
        *,
        recovery_code_count: int = 10,
    ) -> tuple[UserRecord, tuple[str, ...]]:
        """Atomically create the first account and return its one-time recovery codes."""
        normalized = self.normalize_email(email)
        if not 1 <= recovery_code_count <= 20:
            raise ValueError("recovery code count must be between 1 and 20")
        password_digest = hash_password(password)
        now = datetime.now(timezone.utc)
        user_id = str(uuid4())
        codes = tuple(secrets.token_urlsafe(24) for _ in range(recovery_code_count))
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute("SELECT COUNT(*) AS count FROM users").fetchone()["count"]
            if count:
                raise ValueError("initial account has already been created")
            connection.execute(
                """INSERT INTO users (user_id, email, password_digest, created_at)
                   VALUES (?, ?, ?, ?)""",
                (user_id, normalized, password_digest, now.isoformat()),
            )
            for code in codes:
                connection.execute(
                    """INSERT INTO recovery_codes
                       (code_id, user_id, code_digest, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (
                        str(uuid4()), user_id,
                        hashlib.sha256(code.encode("utf-8")).hexdigest(),
                        now.isoformat(),
                    ),
                )
        return UserRecord(user_id, normalized, now), codes

    def count_users(self) -> int:
        with self._connection() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM users").fetchone()
        return int(row["count"])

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

    def authenticate(
        self,
        email: str,
        password: str,
        *,
        now: datetime | None = None,
        client_ip: str | None = None,
    ) -> UserRecord | None:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        try:
            normalized = self.normalize_email(email)
            identity_material = f"email:{normalized}"
        except (TypeError, ValueError):
            normalized = None
            identity_material = f"email:invalid:{type(email).__name__}:{str(email)[:254]}"
        identity_keys = [
            (
                hashlib.sha256(identity_material.encode("utf-8")).hexdigest(),
                self._max_failed_attempts,
                self._lockout_duration,
            )
        ]
        if isinstance(client_ip, str) and client_ip.strip():
            ip_material = f"ip:{client_ip.strip()}"
            identity_keys.append((
                hashlib.sha256(ip_material.encode("utf-8")).hexdigest(),
                self._max_ip_failed_attempts,
                self._ip_lockout_duration,
            ))
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = None
            if normalized is not None:
                row = connection.execute(
                    "SELECT * FROM users WHERE email = ?",
                    (normalized,),
                ).fetchone()
            attempts = [
                connection.execute(
                    "SELECT * FROM login_attempts WHERE identity_hash = ?",
                    (identity_hash,),
                ).fetchone()
                for identity_hash, _, _ in identity_keys
            ]
            locked = any(
                attempt is not None
                and attempt["locked_until"] is not None
                and current < datetime.fromisoformat(attempt["locked_until"])
                for attempt in attempts
            )
            digest = row["password_digest"] if row is not None else self._dummy_digest
            valid = verify_password(password, digest)
            if locked or row is None or not valid or row["disabled_at"] is not None:
                for (identity_hash, threshold, duration), attempt in zip(identity_keys, attempts):
                    failures = (attempt["failed_attempts"] if attempt is not None else 0) + 1
                    existing_lock = (
                        datetime.fromisoformat(attempt["locked_until"])
                        if attempt is not None and attempt["locked_until"] else None
                    )
                    next_lock = existing_lock if locked and existing_lock and current < existing_lock else None
                    if failures >= threshold and next_lock is None:
                        next_lock = current + duration
                    connection.execute(
                        """INSERT INTO login_attempts (identity_hash, failed_attempts, locked_until)
                           VALUES (?, ?, ?)
                           ON CONFLICT(identity_hash) DO UPDATE SET
                             failed_attempts = excluded.failed_attempts,
                             locked_until = excluded.locked_until""",
                        (
                            identity_hash,
                            failures,
                            next_lock.isoformat() if next_lock else None,
                        ),
                    )
                return None
            for identity_hash, _, _ in identity_keys:
                connection.execute(
                    "DELETE FROM login_attempts WHERE identity_hash = ?",
                    (identity_hash,),
                )
            return self._to_record(row)

    def issue_recovery_codes(self, user_id: str, *, count: int = 10) -> tuple[str, ...]:
        if not 1 <= count <= 20:
            raise ValueError("recovery code count must be between 1 and 20")
        now = datetime.now(timezone.utc)
        codes = tuple(secrets.token_urlsafe(24) for _ in range(count))
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            user = connection.execute(
                "SELECT user_id FROM users WHERE user_id = ? AND disabled_at IS NULL",
                (user_id,),
            ).fetchone()
            if user is None:
                raise ValueError("user does not exist or is disabled")
            connection.execute(
                "DELETE FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
                (user_id,),
            )
            for code in codes:
                digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
                connection.execute(
                    """INSERT INTO recovery_codes
                       (code_id, user_id, code_digest, created_at)
                       VALUES (?, ?, ?, ?)""",
                    (str(uuid4()), user_id, digest, now.isoformat()),
                )
        return codes

    def reset_password_with_recovery(
        self,
        email: str,
        recovery_code: str,
        new_password: str,
        *,
        now: datetime | None = None,
        client_ip: str | None = None,
    ) -> bool:
        try:
            normalized = self.normalize_email(email)
        except (TypeError, ValueError):
            normalized = None
        code_value = recovery_code if isinstance(recovery_code, str) else ""
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        ip_value = client_ip.strip() if isinstance(client_ip, str) and client_ip.strip() else "unknown"
        ip_hash = hashlib.sha256(f"recovery-ip:{ip_value}".encode("utf-8")).hexdigest()
        code_digest = hashlib.sha256(code_value.encode("utf-8")).hexdigest()
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            attempt = connection.execute(
                "SELECT * FROM recovery_attempts WHERE ip_hash = ?",
                (ip_hash,),
            ).fetchone()
            locked_until = (
                datetime.fromisoformat(attempt["locked_until"])
                if attempt is not None and attempt["locked_until"] else None
            )
            if locked_until is not None and current < locked_until:
                return False
            user = None
            if normalized is not None:
                user = connection.execute(
                    "SELECT * FROM users WHERE email = ? AND disabled_at IS NULL",
                    (normalized,),
                ).fetchone()
            recovery = None
            if user is not None and code_value:
                recovery = connection.execute(
                    """SELECT code_id FROM recovery_codes
                       WHERE user_id = ? AND code_digest = ? AND used_at IS NULL""",
                    (user["user_id"], code_digest),
                ).fetchone()
            if user is None or recovery is None:
                failures = (attempt["failed_attempts"] if attempt is not None else 0) + 1
                next_lock = current + self._recovery_lockout_duration if failures >= self._max_recovery_attempts else None
                connection.execute(
                    """INSERT INTO recovery_attempts (ip_hash, failed_attempts, locked_until)
                       VALUES (?, ?, ?)
                       ON CONFLICT(ip_hash) DO UPDATE SET
                         failed_attempts = excluded.failed_attempts,
                         locked_until = excluded.locked_until""",
                    (ip_hash, failures, next_lock.isoformat() if next_lock else None),
                )
                return False
            new_digest = hash_password(new_password)
            connection.execute(
                "UPDATE users SET password_digest = ? WHERE user_id = ?",
                (new_digest, user["user_id"]),
            )
            connection.execute(
                "UPDATE recovery_codes SET used_at = ? WHERE code_id = ? AND used_at IS NULL",
                (current.isoformat(), recovery["code_id"]),
            )
            connection.execute(
                "DELETE FROM login_attempts WHERE identity_hash = ?",
                (hashlib.sha256(f"email:{normalized}".encode("utf-8")).hexdigest(),),
            )
            connection.execute(
                "DELETE FROM login_attempts WHERE identity_hash = ?",
                (hashlib.sha256(f"ip:{ip_value}".encode("utf-8")).hexdigest(),),
            )
            connection.execute(
                "DELETE FROM recovery_attempts WHERE ip_hash = ?",
                (ip_hash,),
            )
            # Invalidate all sessions in the same transaction as the password
            # reset so previously issued bearer tokens cannot remain active.
            connection.execute(
                """UPDATE sessions SET revoked_at = ?
                   WHERE owner_id = ? AND revoked_at IS NULL""",
                (current.isoformat(), user["user_id"]),
            )
        return True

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

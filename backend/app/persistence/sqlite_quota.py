"""Durable, provider-neutral quota reservations for zero-budget inference.

The ledger never invents provider limits. A provider adapter must supply an
authoritative remaining-request observation before reservations can be made.
Unknown, stale, reset-expired, or cooling-down quota state fails closed.

SQLite is intended for AETHER's local/single-host runtime. Multi-host deployments
must replace this adapter with a shared transactional store.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Mapping


class QuotaUnavailable(RuntimeError):
    """Raised when safe request capacity cannot be proven."""


class ReservationStatus(StrEnum):
    RESERVED = "reserved"
    CONSUMED = "consumed"
    RELEASED = "released"
    RECONCILED = "reconciled"


@dataclass(frozen=True, slots=True)
class QuotaState:
    provider: str
    model: str
    provider_remaining: int
    locally_reserved: int
    available: int
    observed_at: datetime
    reset_at: datetime | None
    cooldown_until: datetime | None
    observed_headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class QuotaReservation:
    reservation_id: str
    provider: str
    model: str
    created_at: datetime
    status: ReservationStatus


def _epoch(value: datetime, name: str) -> float:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return value.timestamp()


def _utc(value: float | None) -> datetime | None:
    return datetime.fromtimestamp(value, timezone.utc) if value is not None else None


class SQLiteQuotaLedger:
    """Atomic quota snapshots, in-flight reservations, and cooldown state."""

    def __init__(self, database_path: str | Path, *, max_observation_age_seconds: float = 300) -> None:
        if max_observation_age_seconds <= 0:
            raise ValueError("max_observation_age_seconds must be positive")
        self._path = str(database_path)
        if self._path == ":memory:":
            raise ValueError("use a file-backed database; repository operations open separate connections")
        database_file = Path(self._path)
        if database_file.is_symlink():
            raise ValueError("database path must not be a symbolic link")
        database_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._max_age = float(max_observation_age_seconds)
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
                CREATE TABLE IF NOT EXISTS provider_quota_state (
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    provider_remaining INTEGER NOT NULL CHECK(provider_remaining >= 0),
                    observed_at REAL NOT NULL,
                    reset_at REAL,
                    cooldown_until REAL,
                    observed_headers_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY(provider, model)
                );
                CREATE TABLE IF NOT EXISTS provider_quota_reservations (
                    reservation_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('reserved', 'consumed', 'released', 'reconciled')),
                    updated_at REAL NOT NULL,
                    FOREIGN KEY(provider, model)
                        REFERENCES provider_quota_state(provider, model) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_quota_reservations_active
                    ON provider_quota_reservations(provider, model, created_at, status);
            """)
            columns = {
                row["name"] for row in connection.execute(
                    "PRAGMA table_info(provider_quota_state)"
                )
            }
            if "observed_headers_json" not in columns:
                connection.execute(
                    "ALTER TABLE provider_quota_state ADD COLUMN observed_headers_json TEXT NOT NULL DEFAULT '{}'"
                )

    def observe(
        self,
        provider: str,
        model: str,
        remaining: int,
        *,
        observed_at: datetime | None = None,
        reset_at: datetime | None = None,
        observed_headers: Mapping[str, str] | None = None,
    ) -> QuotaState:
        """Persist an authoritative provider snapshot and reconcile older attempts.

        The observation timestamp must advance. Older/equal observations cannot
        overwrite newer quota knowledge. A provider reset is never inferred.
        """
        if not provider.strip() or not model.strip():
            raise ValueError("provider and model must be non-empty")
        if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining < 0:
            raise ValueError("remaining must be a non-negative integer")
        current = observed_at or datetime.now(timezone.utc)
        observed_epoch = _epoch(current, "observed_at")
        reset_epoch = _epoch(reset_at, "reset_at") if reset_at is not None else None
        allowed_headers = {
            "x-ratelimit-limit-requests",
            "x-ratelimit-remaining-requests",
            "x-ratelimit-reset-requests",
            "retry-after",
            "ratelimit-limit",
            "ratelimit-remaining",
            "ratelimit-reset",
        }
        safe_headers: dict[str, str] = {}
        for key, value in (observed_headers or {}).items():
            normalized_key = str(key).strip().casefold()
            if normalized_key in allowed_headers and isinstance(value, str) and len(value) <= 256:
                safe_headers[normalized_key] = value
        headers_json = json.dumps(safe_headers, sort_keys=True, separators=(",", ":"))
        if reset_epoch is not None and reset_epoch <= observed_epoch:
            raise ValueError("reset_at must be later than observed_at")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT provider_remaining, observed_at, reset_at FROM provider_quota_state WHERE provider = ? AND model = ?",
                (provider, model),
            ).fetchone()
            if existing is not None and observed_epoch <= existing["observed_at"]:
                raise QuotaUnavailable("quota observation is stale or out of order")
            effective_remaining = remaining
            if existing is not None:
                previous_reset = existing["reset_at"]
                reset_boundary_passed = (
                    previous_reset is not None and observed_epoch >= previous_reset
                )
                if not reset_boundary_passed:
                    unsettled_since_snapshot = connection.execute(
                        """SELECT COUNT(*) FROM provider_quota_reservations
                           WHERE provider = ? AND model = ? AND created_at >= ?
                             AND status IN ('reserved', 'consumed')""",
                        (provider, model, existing["observed_at"]),
                    ).fetchone()[0]
                    # A newer timestamp does not prove a newer provider quota
                    # snapshot. Never let a lagging endpoint erase local spends.
                    conservative_ceiling = max(
                        0, existing["provider_remaining"] - unsettled_since_snapshot
                    )
                    effective_remaining = min(remaining, conservative_ceiling)
            connection.execute(
                """INSERT INTO provider_quota_state
                   (provider, model, provider_remaining, observed_at, reset_at, cooldown_until, observed_headers_json)
                   VALUES (?, ?, ?, ?, ?, NULL, ?)
                   ON CONFLICT(provider, model) DO UPDATE SET
                     provider_remaining = excluded.provider_remaining,
                     observed_at = excluded.observed_at,
                     reset_at = CASE
                       WHEN provider_quota_state.reset_at IS NOT NULL
                            AND provider_quota_state.reset_at <= excluded.observed_at
                         THEN excluded.reset_at
                       ELSE COALESCE(excluded.reset_at, provider_quota_state.reset_at) END,
                     observed_headers_json = excluded.observed_headers_json,
                     cooldown_until = CASE
                       WHEN provider_quota_state.cooldown_until <= excluded.observed_at THEN NULL
                       ELSE provider_quota_state.cooldown_until END""",
                (provider, model, effective_remaining, observed_epoch, reset_epoch, headers_json),
            )
            connection.execute(
                """UPDATE provider_quota_reservations SET status = 'reconciled', updated_at = ?
                   WHERE provider = ? AND model = ? AND created_at <= ?
                     AND status IN ('reserved', 'consumed')""",
                (observed_epoch, provider, model, observed_epoch),
            )
        return self.state(provider, model, now=current)

    def reserve(
        self,
        provider: str,
        model: str,
        *,
        now: datetime | None = None,
    ) -> QuotaReservation:
        """Atomically reserve one request against a fresh authoritative snapshot."""
        current = now or datetime.now(timezone.utc)
        now_epoch = _epoch(current, "now")
        reservation_id = str(uuid.uuid4())
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            state = connection.execute(
                "SELECT * FROM provider_quota_state WHERE provider = ? AND model = ?",
                (provider, model),
            ).fetchone()
            if state is None:
                raise QuotaUnavailable("quota is unknown; provider observation required")
            age = now_epoch - state["observed_at"]
            if age < 0 or age > self._max_age:
                raise QuotaUnavailable("quota observation is stale; refresh required")
            if state["reset_at"] is not None and now_epoch >= state["reset_at"]:
                raise QuotaUnavailable("provider quota reset boundary passed; refresh required")
            if state["cooldown_until"] is not None and now_epoch < state["cooldown_until"]:
                raise QuotaUnavailable("provider is in cooldown")
            reserved = connection.execute(
                """SELECT COUNT(*) FROM provider_quota_reservations
                   WHERE provider = ? AND model = ? AND created_at >= ?
                     AND status IN ('reserved', 'consumed')""",
                (provider, model, state["observed_at"]),
            ).fetchone()[0]
            if state["provider_remaining"] - reserved <= 0:
                raise QuotaUnavailable("no unreserved free requests remain")
            connection.execute(
                """INSERT INTO provider_quota_reservations
                   (reservation_id, provider, model, created_at, status, updated_at)
                   VALUES (?, ?, ?, ?, 'reserved', ?)""",
                (reservation_id, provider, model, now_epoch, now_epoch),
            )
        return QuotaReservation(
            reservation_id, provider, model, current, ReservationStatus.RESERVED
        )

    def settle(
        self,
        reservation_id: str,
        status: ReservationStatus,
        *,
        now: datetime | None = None,
    ) -> QuotaReservation:
        """Mark known dispatch outcomes; unknown outcomes must remain RESERVED."""
        if status not in {ReservationStatus.CONSUMED, ReservationStatus.RELEASED}:
            raise ValueError("settlement must be CONSUMED or RELEASED")
        current = now or datetime.now(timezone.utc)
        now_epoch = _epoch(current, "now")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM provider_quota_reservations WHERE reservation_id = ?",
                (reservation_id,),
            ).fetchone()
            if row is None:
                raise KeyError("quota reservation not found")
            existing = ReservationStatus(row["status"])
            if existing is ReservationStatus.RECONCILED:
                raise QuotaUnavailable("reservation already reconciled by a newer provider snapshot")
            if existing is not ReservationStatus.RESERVED:
                if existing is status:
                    return QuotaReservation(
                        row["reservation_id"], row["provider"], row["model"],
                        datetime.fromtimestamp(row["created_at"], timezone.utc), existing,
                    )
                raise QuotaUnavailable("reservation has already been settled")
            connection.execute(
                "UPDATE provider_quota_reservations SET status = ?, updated_at = ? WHERE reservation_id = ?",
                (status.value, now_epoch, reservation_id),
            )
        return QuotaReservation(
            reservation_id, row["provider"], row["model"],
            datetime.fromtimestamp(row["created_at"], timezone.utc), status,
        )

    def set_cooldown(
        self,
        provider: str,
        model: str,
        until: datetime,
        *,
        now: datetime | None = None,
    ) -> None:
        until_epoch = _epoch(until, "until")
        current = now or datetime.now(timezone.utc)
        now_epoch = _epoch(current, "now")
        if until_epoch <= now_epoch:
            raise ValueError("cooldown must end in the future")
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """UPDATE provider_quota_state SET cooldown_until =
                   CASE WHEN cooldown_until IS NULL OR cooldown_until < ? THEN ? ELSE cooldown_until END
                   WHERE provider = ? AND model = ?""",
                (until_epoch, until_epoch, provider, model),
            )
            if cursor.rowcount != 1:
                raise QuotaUnavailable("cannot set cooldown without known quota state")

    def state(
        self,
        provider: str,
        model: str,
        *,
        now: datetime | None = None,
    ) -> QuotaState:
        current = now or datetime.now(timezone.utc)
        now_epoch = _epoch(current, "now")
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM provider_quota_state WHERE provider = ? AND model = ?",
                (provider, model),
            ).fetchone()
            if row is None:
                raise QuotaUnavailable("quota is unknown; provider observation required")
            reserved = connection.execute(
                """SELECT COUNT(*) FROM provider_quota_reservations
                   WHERE provider = ? AND model = ? AND created_at >= ?
                     AND status IN ('reserved', 'consumed')""",
                (provider, model, row["observed_at"]),
            ).fetchone()[0]
        return QuotaState(
            provider, model, row["provider_remaining"], reserved,
            max(0, row["provider_remaining"] - reserved),
            datetime.fromtimestamp(row["observed_at"], timezone.utc),
            _utc(row["reset_at"]), _utc(row["cooldown_until"]),
            tuple(sorted(json.loads(row["observed_headers_json"]).items())),
        )

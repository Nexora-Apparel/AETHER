"""Opaque session token primitives; persistence and HTTP transport are separate.

Tokens are random high-entropy values. Only their SHA-256 digests should be
stored in the database. This module does not implement refresh rotation,
revocation storage, cookies, or authentication endpoints.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4


@dataclass(frozen=True, slots=True)
class IssuedSessionToken:
    token_id: str
    raw_token: str
    token_digest: str
    created_at: datetime
    expires_at: datetime


def issue_session_token(*, ttl: timedelta, now: datetime | None = None) -> IssuedSessionToken:
    if ttl.total_seconds() <= 0:
        raise ValueError("token lifetime must be positive")
    issued_at = now or datetime.now(timezone.utc)
    if issued_at.tzinfo is None or issued_at.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    raw = secrets.token_urlsafe(32)
    return IssuedSessionToken(
        token_id=str(uuid4()),
        raw_token=raw,
        token_digest=digest_session_token(raw),
        created_at=issued_at,
        expires_at=issued_at + ttl,
    )


def digest_session_token(raw_token: str) -> str:
    if not isinstance(raw_token, str) or not raw_token:
        raise ValueError("session token must be a non-empty string")
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_session_token(
    raw_token: str,
    stored_digest: str,
    *,
    expires_at: datetime,
    now: datetime | None = None,
) -> bool:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if expires_at.tzinfo is None or expires_at.utcoffset() is None:
        raise ValueError("expires_at must be timezone-aware")
    if current >= expires_at:
        return False
    try:
        candidate = digest_session_token(raw_token)
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(candidate, stored_digest)

"""Versioned password hashing using Python's memory-hard scrypt primitive.

This module stores only salted password verifiers. It does not implement account
recovery, session issuance, rate limiting, or a complete authentication system.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets


_ALGORITHM = "scrypt"
_N = 2**14
_R = 8
_P = 1
_KEY_LENGTH = 32
_SALT_LENGTH = 16
_MAX_PASSWORD_LENGTH = 1024
_MAX_MEMORY = 64 * 1024 * 1024


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    if len(password) > _MAX_PASSWORD_LENGTH:
        raise ValueError("password exceeds the supported maximum length")
    salt = secrets.token_bytes(_SALT_LENGTH)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_N,
        r=_R,
        p=_P,
        dklen=_KEY_LENGTH,
        maxmem=_MAX_MEMORY,
    )
    encode = lambda value: base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")
    return "$".join((_ALGORITHM, str(_N), str(_R), str(_P), encode(salt), encode(derived)))


def verify_password(password: str, encoded: str) -> bool:
    if not isinstance(password, str) or not password or len(password) > _MAX_PASSWORD_LENGTH:
        return False
    try:
        algorithm, n_text, r_text, p_text, salt_text, digest_text = encoded.split("$")
        if algorithm != _ALGORITHM:
            return False
        n, r, p = int(n_text), int(r_text), int(p_text)
        # Accept only the parameters currently emitted by this implementation.
        # This prevents attacker-controlled verifier strings from requesting
        # unbounded CPU or memory during login.
        if (n, r, p) != (_N, _R, _P):
            return False
        decode = lambda value: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        salt = decode(salt_text)
        expected = decode(digest_text)
        if len(salt) != _SALT_LENGTH or len(expected) != _KEY_LENGTH:
            return False
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=_KEY_LENGTH,
            maxmem=_MAX_MEMORY,
        )
        return hmac.compare_digest(actual, expected)
    except (AttributeError, ValueError, TypeError, binascii.Error):
        return False

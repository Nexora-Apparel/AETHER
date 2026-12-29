"""Cloudflare Access JWT verification for the AETHER edge runtime.

A Worker must be protected by a Worker-level Access policy. This module still
verifies the signed assertion; it never trusts the email header by itself.
"""
from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any


class AccessIdentityError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class AccessIdentity:
    email: str
    owner_id: str


def _b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise AccessIdentityError("Access assertion is malformed")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (ValueError, TypeError):
        raise AccessIdentityError("Access assertion is malformed") from None


def parse_jwt(token: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    """Parse compact JWT structure; signature verification is a separate mandatory step."""
    if not isinstance(token, str) or len(token) > 16_384:
        raise AccessIdentityError("Access assertion is missing or too large")
    parts = token.split(".")
    if len(parts) != 3:
        raise AccessIdentityError("Access assertion is malformed")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        payload = json.loads(_b64url_decode(parts[1]))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AccessIdentityError("Access assertion is malformed") from None
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise AccessIdentityError("Access assertion is malformed")
    if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
        raise AccessIdentityError("Unsupported Access assertion signature")
    signature = _b64url_decode(parts[2])
    signing_input = (parts[0] + "." + parts[1]).encode("ascii")
    return header, payload, signature, signing_input


def validate_claims(
    payload: dict[str, Any],
    *,
    issuer: str,
    audience: str,
    now: int | None = None,
) -> str:
    current = int(time.time()) if now is None else now
    if payload.get("iss") != issuer:
        raise AccessIdentityError("Access assertion issuer is invalid")
    token_aud = payload.get("aud")
    audiences = token_aud if isinstance(token_aud, list) else [token_aud]
    if audience not in audiences:
        raise AccessIdentityError("Access assertion audience is invalid")
    exp = payload.get("exp")
    nbf = payload.get("nbf", 0)
    if not isinstance(exp, (int, float)) or current >= exp:
        raise AccessIdentityError("Access assertion has expired")
    if not isinstance(nbf, (int, float)) or current < nbf:
        raise AccessIdentityError("Access assertion is not active")
    email = payload.get("email")
    if not isinstance(email, str) or not email.strip() or len(email) > 254:
        raise AccessIdentityError("Access identity has no valid email")
    return email.strip().casefold()


def owner_key(email: str) -> str:
    """Stable opaque owner identifier; never store an email as a tenant key."""
    normalized = email.strip().casefold()
    if not normalized or "@" not in normalized:
        raise AccessIdentityError("Access identity has no valid email")
    return hashlib.sha256(("AETHER:owner:v1:" + normalized).encode("utf-8")).hexdigest()


_JWKS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


async def _load_jwks(issuer: str, *, force_refresh: bool = False) -> dict[str, Any]:
    cached = _JWKS_CACHE.get(issuer)
    if not force_refresh and cached and cached[0] > time.time():
        return cached[1]

    from js import fetch

    response = await fetch(issuer.rstrip("/") + "/cdn-cgi/access/certs")
    if not response.ok:
        raise AccessIdentityError("Could not retrieve Access signing keys")
    # Parse response text with Python's JSON decoder to avoid JS proxy
    # conversion failures when handling Response.json() in the Worker runtime.
    raw_document = await response.text()
    try:
        document = json.loads(str(raw_document))
    except (TypeError, ValueError):
        raise AccessIdentityError("Access signing-key response is not valid JSON") from None
    if not isinstance(document, dict) or not isinstance(document.get("keys"), list):
        raise AccessIdentityError("Access signing-key response is invalid")
    _JWKS_CACHE[issuer] = (time.time() + 600, document)
    return document


async def verify_access_jwt(
    token: str,
    *,
    team_domain: str,
    audience: str,
    now: int | None = None,
) -> AccessIdentity:
    """Verify RS256 signature and mandatory issuer/audience/time/email claims."""
    issuer = team_domain.rstrip("/")
    if not issuer.startswith("https://"):
        raise AccessIdentityError("Access issuer must use HTTPS")

    header, payload, signature, signing_input = parse_jwt(token)
    email = validate_claims(
        payload,
        issuer=issuer,
        audience=audience,
        now=now,
    )
    jwks = await _load_jwks(issuer)
    jwk = next(
        (
            item for item in jwks["keys"]
            if isinstance(item, dict)
            and item.get("kid") == header["kid"]
            and item.get("kty") == "RSA"
            and item.get("use", "sig") == "sig"
        ),
        None,
    )
    if jwk is None:
        # Refresh once: Access may rotate keys while an isolate has cached JWKS.
        jwks = await _load_jwks(issuer, force_refresh=True)
        jwk = next((item for item in jwks["keys"] if isinstance(item, dict)
                    and item.get("kid") == header["kid"] and item.get("kty") == "RSA"
                    and item.get("use", "sig") == "sig"), None)
    if jwk is None:
        raise AccessIdentityError("Access signing key was not found after JWKS refresh")

    from js import Object, Uint8Array, crypto
    from pyodide.ffi import to_js

    public_key = await crypto.subtle.importKey(
        "jwk",
        to_js(jwk, dict_converter=Object.fromEntries),
        to_js({"name": "RSASSA-PKCS1-v1_5", "hash": "SHA-256"}, dict_converter=Object.fromEntries),
        False,
        to_js(["verify"]),
    )

    signature_bytes = Uint8Array.new(len(signature))
    message_bytes = Uint8Array.new(len(signing_input))
    for index, value in enumerate(signature):
        signature_bytes[index] = value
    for index, value in enumerate(signing_input):
        message_bytes[index] = value

    try:
        valid = await crypto.subtle.verify(
            "RSASSA-PKCS1-v1_5", public_key, signature_bytes, message_bytes,
        )
    except Exception:
        raise AccessIdentityError("Access assertion signature verification failed") from None
    if not bool(valid):
        raise AccessIdentityError("Access assertion signature is invalid")

    return AccessIdentity(email=email, owner_id=owner_key(email))

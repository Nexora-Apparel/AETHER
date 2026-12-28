"""AES-GCM encryption using the Cloudflare Workers Web Crypto runtime."""
from __future__ import annotations

import base64


class EncryptionConfigurationError(ValueError):
    pass


async def encrypt_task_input(
    plaintext: str, *, key_b64: str, owner_id: str, task_id: str
) -> tuple[bytes, bytes]:
    """Encrypt task instructions with AES-256-GCM and owner/task-bound AAD.

    The key is supplied only through a Worker secret. D1 stores the nonce and
    authenticated ciphertext, never the key or plaintext.
    """
    if not isinstance(key_b64, str) or not key_b64.strip():
        raise EncryptionConfigurationError("AETHER encryption key is not configured")
    try:
        key_bytes = base64.b64decode(key_b64, validate=True)
    except (ValueError, TypeError):
        raise EncryptionConfigurationError("AETHER encryption key is malformed") from None
    if len(key_bytes) != 32:
        raise EncryptionConfigurationError("AETHER encryption key must decode to 32 bytes")
    if not isinstance(plaintext, str) or len(plaintext) > 16_000:
        raise ValueError("task instruction must be a string of at most 16000 characters")

    from js import Object, Uint8Array, crypto
    from pyodide.ffi import to_js

    def _uint8(data: bytes):
        view = Uint8Array.new(len(data))
        for index, value in enumerate(data):
            view[index] = value
        return view

    key = await crypto.subtle.importKey(
        "raw",
        _uint8(key_bytes),
        to_js({"name": "AES-GCM"}, dict_converter=Object.fromEntries),
        False,
        to_js(["encrypt"]),
    )
    nonce = Uint8Array.new(12)
    crypto.getRandomValues(nonce)
    aad = f"AETHER:task-input:v1:{owner_id}:{task_id}".encode("utf-8")
    algorithm = to_js(
        {"name": "AES-GCM", "iv": nonce, "additionalData": _uint8(aad)},
        dict_converter=Object.fromEntries,
    )
    ciphertext = await crypto.subtle.encrypt(
        algorithm, key, _uint8(plaintext.encode("utf-8"))
    )
    return bytes(nonce.to_py()), bytes(Uint8Array.new(ciphertext).to_py())

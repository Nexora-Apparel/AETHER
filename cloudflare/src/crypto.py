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




async def decrypt_task_input(
    nonce_bytes: bytes, ciphertext_bytes: bytes, *, key_b64: str,
    owner_id: str, task_id: str,
) -> str:
    """Decrypt task instructions only within their original owner/task scope."""
    if not isinstance(key_b64, str) or not key_b64.strip():
        raise EncryptionConfigurationError("AETHER encryption key is not configured")
    try:
        key_bytes = base64.b64decode(key_b64, validate=True)
    except (ValueError, TypeError):
        raise EncryptionConfigurationError("AETHER encryption key is malformed") from None
    if len(key_bytes) != 32:
        raise EncryptionConfigurationError("AETHER encryption key must decode to 32 bytes")
    if len(nonce_bytes) != 12 or len(ciphertext_bytes) <= 16:
        raise ValueError("encrypted task input is malformed")

    from js import Object, Uint8Array, crypto
    from pyodide.ffi import to_js

    def uint8(data: bytes):
        view = Uint8Array.new(len(data))
        for index, value in enumerate(data):
            view[index] = value
        return view

    key = await crypto.subtle.importKey(
        "raw", uint8(key_bytes),
        to_js({"name": "AES-GCM"}, dict_converter=Object.fromEntries),
        False, to_js(["decrypt"]),
    )
    aad = f"AETHER:task-input:v1:{owner_id}:{task_id}".encode("utf-8")
    algorithm = to_js(
        {"name": "AES-GCM", "iv": uint8(bytes(nonce_bytes)), "additionalData": uint8(aad)},
        dict_converter=Object.fromEntries,
    )
    plaintext = await crypto.subtle.decrypt(
        algorithm, key, uint8(bytes(ciphertext_bytes))
    )
    return bytes(Uint8Array.new(plaintext).to_py()).decode("utf-8")


async def encrypt_chat_message(
    plaintext: str, *, key_b64: str, owner_id: str,
    conversation_id: str, message_id: str,
) -> tuple[bytes, bytes]:
    """Encrypt one chat message with conversation- and owner-bound AES-GCM AAD."""
    if not isinstance(key_b64, str) or not key_b64.strip():
        raise EncryptionConfigurationError("AETHER encryption key is not configured")
    try:
        key_bytes = base64.b64decode(key_b64, validate=True)
    except (ValueError, TypeError):
        raise EncryptionConfigurationError("AETHER encryption key is malformed") from None
    if len(key_bytes) != 32:
        raise EncryptionConfigurationError("AETHER encryption key must decode to 32 bytes")
    if not isinstance(plaintext, str) or not plaintext or len(plaintext) > 16000:
        raise ValueError("chat message must contain 1..16000 characters")

    from js import Object, Uint8Array, crypto
    from pyodide.ffi import to_js

    def uint8(data: bytes):
        view = Uint8Array.new(len(data))
        for index, value in enumerate(data):
            view[index] = value
        return view

    key = await crypto.subtle.importKey(
        "raw", uint8(key_bytes),
        to_js({"name": "AES-GCM"}, dict_converter=Object.fromEntries),
        False, to_js(["encrypt"]),
    )
    nonce = Uint8Array.new(12)
    crypto.getRandomValues(nonce)
    aad = f"AETHER:chat-message:v1:{owner_id}:{conversation_id}:{message_id}".encode()
    algorithm = to_js(
        {"name": "AES-GCM", "iv": nonce, "additionalData": uint8(aad)},
        dict_converter=Object.fromEntries,
    )
    ciphertext = await crypto.subtle.encrypt(
        algorithm, key, uint8(plaintext.encode("utf-8"))
    )
    return bytes(nonce.to_py()), bytes(Uint8Array.new(ciphertext).to_py())


async def decrypt_chat_message(
    nonce_bytes: bytes, ciphertext_bytes: bytes, *, key_b64: str,
    owner_id: str, conversation_id: str, message_id: str,
) -> str:
    """Decrypt a message only within its original owner/conversation/message scope."""
    if not isinstance(key_b64, str) or not key_b64.strip():
        raise EncryptionConfigurationError("AETHER encryption key is not configured")
    try:
        key_bytes = base64.b64decode(key_b64, validate=True)
    except (ValueError, TypeError):
        raise EncryptionConfigurationError("AETHER encryption key is malformed") from None
    if len(key_bytes) != 32:
        raise EncryptionConfigurationError("AETHER encryption key must decode to 32 bytes")

    from js import Object, Uint8Array, crypto
    from pyodide.ffi import to_js

    def uint8(data: bytes):
        view = Uint8Array.new(len(data))
        for index, value in enumerate(data):
            view[index] = value
        return view

    key = await crypto.subtle.importKey(
        "raw", uint8(key_bytes),
        to_js({"name": "AES-GCM"}, dict_converter=Object.fromEntries),
        False, to_js(["decrypt"]),
    )
    aad = f"AETHER:chat-message:v1:{owner_id}:{conversation_id}:{message_id}".encode()
    algorithm = to_js(
        {"name": "AES-GCM", "iv": uint8(bytes(nonce_bytes)), "additionalData": uint8(aad)},
        dict_converter=Object.fromEntries,
    )
    plaintext = await crypto.subtle.decrypt(
        algorithm, key, uint8(bytes(ciphertext_bytes))
    )
    return bytes(Uint8Array.new(plaintext).to_py()).decode("utf-8")

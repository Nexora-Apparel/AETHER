"""Owner-scoped, encrypted conversation persistence in D1."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

try:
    from .crypto import encrypt_chat_message, decrypt_chat_message
    from .d1 import D1Database
except ImportError:
    from crypto import encrypt_chat_message, decrypt_chat_message
    from d1 import D1Database


def _blob(value: Any) -> bytes:
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    converter = getattr(value, "to_py", None)
    if callable(converter):
        value = converter()
    return bytes(value)


class D1ChatRepository:
    def __init__(self, database: D1Database, encryption_key: str) -> None:
        if not encryption_key:
            raise ValueError("chat encryption is not configured")
        self._db = database
        self._key = encryption_key

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    async def list_for_owner(self, owner_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = await self._db.fetch_all(
            """SELECT conversation_id, title, created_at, updated_at
               FROM conversations WHERE owner_id = ?
               ORDER BY updated_at DESC, conversation_id DESC LIMIT ?""",
            (owner_id, limit),
        )
        return rows

    async def get_for_owner(self, conversation_id: str, owner_id: str) -> dict[str, Any] | None:
        return await self._db.fetch_one(
            """SELECT conversation_id, owner_id, title, created_at, updated_at
               FROM conversations WHERE conversation_id = ? AND owner_id = ?""",
            (conversation_id, owner_id),
        )

    async def save_turn(
        self, *, owner_id: str, conversation_id: str | None,
        user_text: str, assistant_text: str,
    ) -> tuple[str, str]:
        now = self._now()
        is_new = conversation_id is None
        conversation_id = conversation_id or str(uuid4())
        user_id, assistant_id = str(uuid4()), str(uuid4())
        title = user_text.strip().replace("\n", " ")[:80] or "New chat"
        user_nonce, user_ciphertext = await encrypt_chat_message(
            user_text, key_b64=self._key, owner_id=owner_id,
            conversation_id=conversation_id, message_id=user_id,
        )
        assistant_nonce, assistant_ciphertext = await encrypt_chat_message(
            assistant_text, key_b64=self._key, owner_id=owner_id,
            conversation_id=conversation_id, message_id=assistant_id,
        )
        # Distinct timestamps preserve user-before-assistant ordering.
        assistant_at = self._now()
        statements: list[tuple[str, tuple[Any, ...]]] = []
        if is_new:
            statements.append((
                """INSERT INTO conversations
                   (conversation_id, owner_id, title, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (conversation_id, owner_id, title, now, assistant_at),
            ))
        else:
            statements.append((
                """UPDATE conversations SET updated_at = ?
                   WHERE conversation_id = ? AND owner_id = ?""",
                (assistant_at, conversation_id, owner_id),
            ))
        statements.extend([
            ("""INSERT INTO conversation_messages
                (message_id, conversation_id, owner_id, role, nonce, content_ciphertext, created_at)
                VALUES (?, ?, ?, 'user', ?, ?, ?)""",
             (user_id, conversation_id, owner_id, user_nonce, user_ciphertext, now)),
            ("""INSERT INTO conversation_messages
                (message_id, conversation_id, owner_id, role, nonce, content_ciphertext, created_at)
                VALUES (?, ?, ?, 'assistant', ?, ?, ?)""",
             (assistant_id, conversation_id, owner_id, assistant_nonce, assistant_ciphertext, assistant_at)),
        ])
        await self._db.batch(statements)
        return conversation_id, title

    async def messages_for_owner(
        self, conversation_id: str, owner_id: str, limit: int = 24
    ) -> list[dict[str, str]]:
        rows = await self._db.fetch_all(
            """SELECT message_id, role, nonce, content_ciphertext, created_at
               FROM conversation_messages
               WHERE conversation_id = ? AND owner_id = ?
               ORDER BY created_at DESC, message_id DESC LIMIT ?""",
            (conversation_id, owner_id, limit),
        )
        result: list[dict[str, str]] = []
        for row in reversed(rows):
            content = await decrypt_chat_message(
                _blob(row["nonce"]), _blob(row["content_ciphertext"]),
                key_b64=self._key, owner_id=owner_id,
                conversation_id=conversation_id, message_id=str(row["message_id"]),
            )
            result.append({
                "role": str(row["role"]), "content": content,
                "created_at": str(row["created_at"]),
            })
        return result

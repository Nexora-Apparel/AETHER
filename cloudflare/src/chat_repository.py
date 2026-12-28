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

    async def delete_for_owner(self, conversation_id: str, owner_id: str) -> bool:
        """Permanently delete one owner's chat and all chat-scoped content atomically."""
        results = await self._db.batch([
            (
                "DELETE FROM conversation_messages WHERE conversation_id = ? AND owner_id = ?",
                (conversation_id, owner_id),
            ),
            (
                "DELETE FROM conversation_memory WHERE conversation_id = ? AND owner_id = ?",
                (conversation_id, owner_id),
            ),
            (
                "DELETE FROM conversations WHERE conversation_id = ? AND owner_id = ?",
                (conversation_id, owner_id),
            ),
        ])
        final = results[-1] if results else None
        if isinstance(final, dict):
            meta = final.get("meta", {})
            return bool(meta.get("changes", 0)) if isinstance(meta, dict) else False
        return False

    async def get_memory_for_owner(
        self, conversation_id: str, owner_id: str
    ) -> str | None:
        """Load the encrypted rolling summary only for its owning user."""
        row = await self._db.fetch_one(
            """SELECT nonce, summary_ciphertext FROM conversation_memory
               WHERE conversation_id = ? AND owner_id = ?""",
            (conversation_id, owner_id),
        )
        if row is None:
            return None
        return await decrypt_chat_message(
            _blob(row["nonce"]), _blob(row["summary_ciphertext"]),
            key_b64=self._key, owner_id=owner_id,
            conversation_id=conversation_id, message_id="conversation-memory-v1",
        )

    async def save_memory_for_owner(
        self, conversation_id: str, owner_id: str, summary: str
    ) -> None:
        """Encrypt and upsert a bounded summary with owner/conversation-bound AAD."""
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 6000:
            raise ValueError("conversation summary must contain 1..6000 characters")
        conversation = await self.get_for_owner(conversation_id, owner_id)
        if conversation is None:
            raise ValueError("conversation does not belong to this owner")
        nonce, ciphertext = await encrypt_chat_message(
            summary.strip(), key_b64=self._key, owner_id=owner_id,
            conversation_id=conversation_id, message_id="conversation-memory-v1",
        )
        await self._db.execute(
            """INSERT INTO conversation_memory
               (conversation_id, owner_id, nonce, summary_ciphertext, version, updated_at)
               VALUES (?, ?, ?, ?, 1, ?)
               ON CONFLICT(conversation_id) DO UPDATE SET
                 owner_id = excluded.owner_id,
                 nonce = excluded.nonce,
                 summary_ciphertext = excluded.summary_ciphertext,
                 version = conversation_memory.version + 1,
                 updated_at = excluded.updated_at
               WHERE conversation_memory.owner_id = excluded.owner_id""",
            (conversation_id, owner_id, nonce, ciphertext, self._now()),
        )

    async def user_turn_count_for_owner(self, conversation_id: str, owner_id: str) -> int:
        row = await self._db.fetch_one(
            """SELECT COUNT(*) AS total FROM conversation_messages
               WHERE conversation_id = ? AND owner_id = ? AND role = 'user'""",
            (conversation_id, owner_id),
        )
        return int(row["total"]) if row else 0

    async def delete_memory_for_owner(self, conversation_id: str, owner_id: str) -> bool:
        """Delete only this owner's saved summary; conversation messages remain intact."""
        result = await self._db.execute(
            "DELETE FROM conversation_memory WHERE conversation_id = ? AND owner_id = ?",
            (conversation_id, owner_id),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

    async def get_personal_memory_for_owner(self, owner_id: str) -> str | None:
        """Load cross-conversation memory for its authenticated owner."""
        row = await self._db.fetch_one(
            "SELECT nonce, memory_ciphertext FROM personal_memory WHERE owner_id = ?",
            (owner_id,),
        )
        if row is None:
            return None
        return await decrypt_chat_message(
            _blob(row["nonce"]), _blob(row["memory_ciphertext"]),
            key_b64=self._key, owner_id=owner_id,
            conversation_id="__aether_personal_memory__", message_id="personal-memory-v1",
        )

    async def save_personal_memory_for_owner(self, owner_id: str, memory: str) -> None:
        """Encrypt a bounded owner-level memory; no conversation can overwrite another owner."""
        if not isinstance(memory, str) or not memory.strip() or len(memory) > 6000:
            raise ValueError("personal memory must contain 1..6000 characters")
        nonce, ciphertext = await encrypt_chat_message(
            memory.strip(), key_b64=self._key, owner_id=owner_id,
            conversation_id="__aether_personal_memory__", message_id="personal-memory-v1",
        )
        await self._db.execute(
            """INSERT INTO personal_memory
               (owner_id, nonce, memory_ciphertext, version, updated_at)
               VALUES (?, ?, ?, 1, ?)
               ON CONFLICT(owner_id) DO UPDATE SET
                 nonce = excluded.nonce,
                 memory_ciphertext = excluded.memory_ciphertext,
                 version = personal_memory.version + 1,
                 updated_at = excluded.updated_at""",
            (owner_id, nonce, ciphertext, self._now()),
        )

    async def delete_personal_memory_for_owner(self, owner_id: str) -> bool:
        result = await self._db.execute(
            "DELETE FROM personal_memory WHERE owner_id = ?",
            (owner_id,),
        )
        meta = result.get("meta", {}) if isinstance(result, dict) else {}
        return bool(meta.get("changes", 0))

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from cloudflare.src.chat_repository import D1ChatRepository


class FakeDatabase:
    def __init__(self):
        self.row = None
        self.calls = []
        self.owner_exists = True

    async def fetch_one(self, sql, params=()):
        self.calls.append(("fetch_one", sql, tuple(params)))
        if "FROM conversations" in sql:
            return {"conversation_id": params[0]} if self.owner_exists else None
        if "FROM conversation_memory" in sql:
            return self.row
        if "COUNT(*)" in sql:
            return {"total": 12}
        return None

    async def execute(self, sql, params=()):
        self.calls.append(("execute", sql, tuple(params)))
        if sql.lstrip().upper().startswith("DELETE"):
            return {"success": True, "meta": {"changes": 1}}
        self.row = {
            "nonce": params[2],
            "summary_ciphertext": params[3],
        }
        return {"success": True, "meta": {"changes": 1}}


class ConversationMemoryRepositoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.repository = D1ChatRepository(self.db, "test-key")

    async def test_save_encrypts_and_binds_owner_and_conversation(self):
        with patch(
            "cloudflare.src.chat_repository.encrypt_chat_message",
            new=AsyncMock(return_value=(b"nonce", b"ciphertext")),
        ) as encrypt:
            await self.repository.save_memory_for_owner("chat-1", "owner-1", "Goal: finish project")
        encrypt.assert_awaited_once_with(
            "Goal: finish project",
            key_b64="test-key",
            owner_id="owner-1",
            conversation_id="chat-1",
            message_id="conversation-memory-v1",
        )
        call = self.db.calls[-1]
        self.assertIn("ON CONFLICT(conversation_id)", call[1])
        self.assertEqual(call[2][:4], ("chat-1", "owner-1", b"nonce", b"ciphertext"))

    async def test_get_memory_is_owner_scoped_and_decrypts(self):
        self.db.row = {"nonce": b"nonce", "summary_ciphertext": b"ciphertext"}
        with patch(
            "cloudflare.src.chat_repository.decrypt_chat_message",
            new=AsyncMock(return_value="Saved goal and next step"),
        ) as decrypt:
            result = await self.repository.get_memory_for_owner("chat-1", "owner-1")
        self.assertEqual(result, "Saved goal and next step")
        self.assertIn("conversation_id = ? AND owner_id = ?", self.db.calls[0][1])
        decrypt.assert_awaited_once()

    async def test_save_rejects_conversation_owned_by_someone_else(self):
        self.db.owner_exists = False
        with self.assertRaises(ValueError):
            await self.repository.save_memory_for_owner("chat-1", "other-owner", "summary")

    async def test_save_rejects_empty_or_oversized_summary(self):
        with self.assertRaises(ValueError):
            await self.repository.save_memory_for_owner("chat-1", "owner-1", " ")
        with self.assertRaises(ValueError):
            await self.repository.save_memory_for_owner("chat-1", "owner-1", "x" * 6001)

    async def test_delete_memory_is_owner_scoped(self):
        deleted = await self.repository.delete_memory_for_owner("chat-1", "owner-1")
        self.assertTrue(deleted)
        self.assertIn("conversation_id = ? AND owner_id = ?", self.db.calls[-1][1])
        self.assertEqual(self.db.calls[-1][2], ("chat-1", "owner-1"))

    async def test_user_turn_count_is_owner_scoped(self):
        count = await self.repository.user_turn_count_for_owner("chat-1", "owner-1")
        self.assertEqual(count, 12)
        self.assertIn("conversation_id = ? AND owner_id = ?", self.db.calls[-1][1])


if __name__ == "__main__":
    unittest.main()

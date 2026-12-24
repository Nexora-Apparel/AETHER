import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.persistence.sqlite_memory import (
    MemoryConflict,
    MemoryIntegrityError,
    MemoryKind,
    MemorySensitivity,
    SQLiteMemoryRepository,
)


class SQLiteMemoryRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "memory.sqlite3"
        self.key = bytes(range(32))
        self.repository = SQLiteMemoryRepository(self.database, self.key)

    def create(self, **overrides):
        values = {
            "owner_id": "owner-1",
            "kind": MemoryKind.SEMANTIC,
            "sensitivity": MemorySensitivity.PUBLIC,
            "title": "Preferred response style",
            "content": "Use concise technical explanations.",
            "source": "user-approved",
            "provenance": "Explicit memory creation",
            "share_with_model": True,
        }
        values.update(overrides)
        return self.repository.create(**values)

    def test_payload_is_encrypted_at_rest_and_survives_reopen(self):
        record = self.create()
        with sqlite3.connect(self.database) as connection:
            row = connection.execute(
                "SELECT payload_ciphertext FROM memory_records WHERE memory_id = ?",
                (record.memory_id,),
            ).fetchone()
        self.assertNotIn(b"concise technical explanations", row[0])
        reopened = SQLiteMemoryRepository(self.database, self.key)
        loaded = reopened.get(record.memory_id, owner_id="owner-1")
        self.assertEqual(loaded.content, "Use concise technical explanations.")

    def test_memory_uses_domain_separated_key_not_raw_root_key(self):
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        record = self.create()
        with sqlite3.connect(self.database) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                "SELECT * FROM memory_records WHERE memory_id = ?",
                (record.memory_id,),
            ).fetchone()
        aad = self.repository._aad(
            row["owner_id"], row["memory_id"], row["kind"],
            row["sensitivity"], row["share_with_model"],
            row["retention_until"], row["version"],
        )
        with self.assertRaises(InvalidTag):
            AESGCM(self.key).decrypt(
                row["nonce"], row["payload_ciphertext"], aad
            )

    def test_memory_is_owner_scoped(self):
        record = self.create()
        self.assertIsNone(self.repository.get(record.memory_id, owner_id="owner-2"))
        self.assertEqual(
            self.repository.list_for_owner(owner_id="owner-2"),
            (),
        )

    def test_model_retrieval_requires_explicit_consent_and_allowed_sensitivity(self):
        shared = self.create()
        private = self.create(
            title="Private preference",
            content="Do not send this to a hosted model.",
            sensitivity=MemorySensitivity.CONFIDENTIAL,
        )
        not_shared = self.create(
            title="Not shared",
            content="Keep this local.",
            share_with_model=False,
        )
        selected = self.repository.list_for_model(owner_id="owner-1")
        self.assertEqual([item.memory_id for item in selected], [shared.memory_id])
        expanded = self.repository.list_for_model(
            owner_id="owner-1",
            allowed_sensitivity=(MemorySensitivity.PUBLIC, MemorySensitivity.CONFIDENTIAL),
        )
        self.assertEqual(
            {item.memory_id for item in expanded},
            {shared.memory_id, private.memory_id},
        )
        self.assertNotIn(not_shared.memory_id, {item.memory_id for item in selected})

    def test_update_uses_optimistic_version_and_reencrypts_payload(self):
        record = self.create()
        updated = self.repository.update(
            record.memory_id,
            owner_id="owner-1",
            expected_version=0,
            title="Updated title",
            content="Updated content.",
            source="user-approved",
            provenance="Corrected by owner",
            sensitivity=MemorySensitivity.INTERNAL,
            share_with_model=True,
            retention_days=None,
        )
        self.assertEqual(updated.version, 1)
        self.assertEqual(updated.content, "Updated content.")
        with self.assertRaises(MemoryConflict):
            self.repository.update(
                record.memory_id,
                owner_id="owner-1",
                expected_version=0,
                title="Stale title",
                content="Stale content.",
                source="user-approved",
                provenance="Stale edit",
                sensitivity=MemorySensitivity.PUBLIC,
                share_with_model=True,
                retention_days=None,
            )

    def test_expired_memory_is_hidden_and_can_be_purged(self):
        now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        record = self.create(retention_days=1, now=now)
        later = now + timedelta(days=2)
        self.assertIsNone(
            self.repository.get(record.memory_id, owner_id="owner-1", now=later)
        )
        self.assertEqual(
            self.repository.list_for_owner(owner_id="owner-1", now=later),
            (),
        )
        self.assertEqual(self.repository.purge_expired(now=later), 1)

    def test_delete_requires_current_version(self):
        record = self.create()
        with self.assertRaises(MemoryConflict):
            self.repository.delete(
                record.memory_id, owner_id="owner-1", expected_version=1
            )
        self.assertTrue(
            self.repository.delete(
                record.memory_id, owner_id="owner-1", expected_version=0
            )
        )
        self.assertIsNone(self.repository.get(record.memory_id, owner_id="owner-1"))

    def test_wrong_key_and_ciphertext_tampering_fail_closed(self):
        record = self.create()
        wrong_key = SQLiteMemoryRepository(self.database, b"x" * 32)
        with self.assertRaises(MemoryIntegrityError):
            wrong_key.get(record.memory_id, owner_id="owner-1")
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "UPDATE memory_records SET payload_ciphertext = ? WHERE memory_id = ?",
                (b"tampered", record.memory_id),
            )
        with self.assertRaises(MemoryIntegrityError):
            self.repository.get(record.memory_id, owner_id="owner-1")

    def test_security_metadata_tampering_breaks_authenticated_decryption(self):
        record = self.create()
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "UPDATE memory_records SET share_with_model = 0 WHERE memory_id = ?",
                (record.memory_id,),
            )
        with self.assertRaises(MemoryIntegrityError):
            self.repository.get(record.memory_id, owner_id="owner-1")

    def test_rejects_invalid_retention_and_oversized_fields(self):
        with self.assertRaises(ValueError):
            self.create(retention_days=0)
        with self.assertRaises(ValueError):
            self.create(title="x" * 513)


if __name__ == "__main__":
    unittest.main()

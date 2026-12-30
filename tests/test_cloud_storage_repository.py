from __future__ import annotations

import sqlite3
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cloudflare.src.cloud_storage_repository import D1CloudFileRepository


class SQLiteD1:
    def __init__(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute(
            "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        migration = Path(__file__).resolve().parents[1] / "cloudflare" / "migrations" / "0015_veltrix_cloud_storage.sql"
        self.connection.executescript(migration.read_text(encoding="utf-8"))

    @staticmethod
    def _result(cursor):
        return {"meta": {"changes": max(0, cursor.rowcount)}}

    async def execute(self, sql, params=()):
        cursor = self.connection.execute(sql, tuple(params))
        self.connection.commit()
        return self._result(cursor)

    async def batch(self, statements):
        results = []
        with self.connection:
            for sql, params in statements:
                cursor = self.connection.execute(sql, tuple(params))
                results.append(self._result(cursor))
        return results

    async def fetch_one(self, sql, params=()):
        row = self.connection.execute(sql, tuple(params)).fetchone()
        return dict(row) if row is not None else None

    async def fetch_all(self, sql, params=()):
        return [dict(row) for row in self.connection.execute(sql, tuple(params)).fetchall()]


class CloudStorageRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = SQLiteD1()
        self.repo = D1CloudFileRepository(self.db)
        self.now = datetime.now(timezone.utc)
        self.stamp = self.now.isoformat()
        self.expiry = (self.now + timedelta(hours=24)).isoformat()

    async def test_quota_reservation_is_atomic_and_released_after_completion(self):
        reserved = await self.repo.create_upload(
            upload_id="u1", file_id="f1", owner_id="owner1", object_key="owners/owner1/f1",
            file_name="clip.mp4", content_type="video/mp4", size_bytes=8_000_000_000,
            now=self.stamp, expires_at=self.expiry,
        )
        self.assertTrue(reserved)
        denied = await self.repo.create_upload(
            upload_id="u2", file_id="f2", owner_id="owner1", object_key="owners/owner1/f2",
            file_name="other.mp4", content_type="video/mp4", size_bytes=1,
            now=self.stamp, expires_at=self.expiry,
        )
        self.assertFalse(denied)
        self.assertTrue(await self.repo.activate_upload("u1", "owner1", "r2-u1", self.stamp))
        self.assertTrue(await self.repo.record_part("u1", "owner1", 1, '"part-etag"', 8_000_000_000, self.stamp))
        self.assertTrue(await self.repo.begin_completion("u1", "owner1", self.stamp))
        self.assertTrue(await self.repo.finish_upload(
            "u1", "owner1", '"file-etag"', 8_000_000_000, self.stamp
        ))
        self.assertIsNotNone(await self.repo.get_file("f1", "owner1"))
        self.assertIsNone(await self.repo.get_file("f1", "someone-else"))
        self.assertEqual(len(await self.repo.list_files("owner1")), 1)
        self.assertTrue(await self.repo.delete_file("f1", "owner1"))
        self.assertTrue(await self.repo.create_upload(
            upload_id="u2", file_id="f2", owner_id="owner1", object_key="owners/owner1/f2",
            file_name="other.mp4", content_type="video/mp4", size_bytes=1,
            now=self.stamp, expires_at=self.expiry,
        ))

    async def test_expired_upload_does_not_consume_quota(self):
        expired = (self.now - timedelta(hours=1)).isoformat()
        self.assertTrue(await self.repo.create_upload(
            upload_id="old", file_id="old-file", owner_id="owner1", object_key="owners/owner1/old",
            file_name="old.bin", content_type="application/octet-stream", size_bytes=8_000_000_000,
            now=expired, expires_at=expired,
        ))
        self.assertTrue(await self.repo.create_upload(
            upload_id="new", file_id="new-file", owner_id="owner1", object_key="owners/owner1/new",
            file_name="new.bin", content_type="application/octet-stream", size_bytes=8_000_000_000,
            now=self.stamp, expires_at=self.expiry,
        ))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path


class VeltrixCloudStorageMigrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute(
            "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        path = Path(__file__).resolve().parents[1] / "cloudflare" / "migrations" / "0015_veltrix_cloud_storage.sql"
        self.connection.executescript(path.read_text(encoding="utf-8"))

    def tearDown(self):
        self.connection.close()

    def test_storage_tables_and_migration_version_exist(self):
        tables = {row[0] for row in self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )}
        self.assertTrue({"cloud_storage_uploads", "cloud_storage_upload_parts", "cloud_files"}.issubset(tables))
        version = self.connection.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("0015_veltrix_cloud_storage",),
        ).fetchone()
        self.assertIsNotNone(version)

    def test_upload_part_foreign_key_and_part_number_are_enforced(self):
        self.connection.execute(
            """INSERT INTO cloud_storage_uploads
               (upload_id,file_id,owner_id,object_key,file_name,content_type,expected_size,
                status,created_at,updated_at,expires_at)
               VALUES ('u1','f1','owner1','owners/owner1/f1','clip.mp4','video/mp4',6,
                       'uploading','now','now','later')"""
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO cloud_storage_upload_parts VALUES ('missing',1,'etag',6,'now')"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(
                "INSERT INTO cloud_storage_upload_parts VALUES ('u1',10001,'etag',6,'now')"
            )


if __name__ == "__main__":
    unittest.main()

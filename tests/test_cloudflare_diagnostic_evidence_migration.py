from __future__ import annotations

import sqlite3
import unittest
from pathlib import Path


class DiagnosticEvidenceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.execute(
            "CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        migration = (
            Path(__file__).resolve().parents[1]
            / "cloudflare" / "migrations" / "0014_diagnostic_evidence.sql"
        )
        self.connection.executescript(migration.read_text(encoding="utf-8"))

    def tearDown(self):
        self.connection.close()

    def test_migration_creates_evidence_ledger_and_version(self):
        columns = {
            row[1] for row in self.connection.execute(
                "PRAGMA table_info(diagnostic_findings)"
            )
        }
        self.assertEqual(
            columns,
            {
                "finding_id", "fingerprint", "source_commit", "file_path",
                "line_start", "line_end", "finding_type", "observed_behavior",
                "expected_behavior", "evidence_json", "confidence", "status",
                "created_at", "updated_at",
            },
        )
        version = self.connection.execute(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("0014_diagnostic_evidence",),
        ).fetchone()
        self.assertIsNotNone(version)

    def test_fingerprint_is_unique_and_confidence_is_bounded(self):
        values = (
            "finding-1", "fingerprint-1", "a" * 40,
            "cloudflare/src/self_improvement.py", 10, 12,
            "suspected_defect", "Observed behavior", "Expected behavior",
            '["line 10 demonstrates the issue"]', 0.8, "unverified",
            "2026-12-30T00:00:00Z", "2026-12-30T00:00:00Z",
        )
        insert = """INSERT INTO diagnostic_findings
            (finding_id,fingerprint,source_commit,file_path,line_start,line_end,
             finding_type,observed_behavior,expected_behavior,evidence_json,
             confidence,status,created_at,updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)"""
        self.connection.execute(insert, values)
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(insert, values)
        invalid = list(values)
        invalid[0] = "finding-2"
        invalid[1] = "fingerprint-2"
        invalid[10] = 1.0
        with self.assertRaises(sqlite3.IntegrityError):
            self.connection.execute(insert, invalid)


if __name__ == "__main__":
    unittest.main()

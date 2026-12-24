import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.persistence.sqlite_sessions import SQLiteSessionRepository


class SQLiteSessionRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "identity.sqlite3"
        self.repo = SQLiteSessionRepository(self.path)
        self.now = datetime(2026, 12, 24, tzinfo=timezone.utc)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_only_digest_is_persisted_and_session_survives_restart(self):
        issued = self.repo.create(
            owner_id="user-1", ttl=timedelta(hours=1), now=self.now,
        )
        reopened = SQLiteSessionRepository(self.path)
        record = reopened.verify(issued.raw_token, now=self.now)
        self.assertIsNotNone(record)
        self.assertEqual(record.owner_id, "user-1")
        self.assertIsNone(record.revoked_at)
        self.assertNotEqual(issued.raw_token, issued.token_digest)

    def test_rotation_revokes_old_token_and_issues_new_one_atomically(self):
        first = self.repo.create(
            owner_id="user-1", ttl=timedelta(hours=1), now=self.now,
        )
        second = self.repo.rotate(
            first.raw_token, ttl=timedelta(hours=1), now=self.now + timedelta(minutes=1),
        )
        self.assertIsNotNone(second)
        self.assertIsNone(self.repo.verify(first.raw_token, now=self.now + timedelta(minutes=1)))
        self.assertIsNotNone(self.repo.verify(second.raw_token, now=self.now + timedelta(minutes=1)))
        self.assertIsNone(self.repo.rotate(
            first.raw_token, ttl=timedelta(hours=1), now=self.now + timedelta(minutes=2),
        ))

    def test_expired_and_unknown_tokens_fail(self):
        issued = self.repo.create(
            owner_id="user-1", ttl=timedelta(seconds=30), now=self.now,
        )
        self.assertIsNone(self.repo.verify(
            issued.raw_token, now=self.now + timedelta(seconds=30),
        ))
        self.assertIsNone(self.repo.verify("not-a-token", now=self.now))

    def test_revoke_and_revoke_all(self):
        first = self.repo.create(owner_id="user-1", ttl=timedelta(hours=1), now=self.now)
        second = self.repo.create(owner_id="user-1", ttl=timedelta(hours=1), now=self.now)
        other = self.repo.create(owner_id="user-2", ttl=timedelta(hours=1), now=self.now)
        self.assertTrue(self.repo.revoke(first.token_id, owner_id="user-1", now=self.now))
        self.assertFalse(self.repo.revoke(first.token_id, owner_id="user-1", now=self.now))
        self.assertEqual(self.repo.revoke_all("user-1", now=self.now), 1)
        self.assertIsNone(self.repo.verify(second.raw_token, now=self.now))
        self.assertIsNotNone(self.repo.verify(other.raw_token, now=self.now))

    def test_empty_owner_is_rejected(self):
        with self.assertRaises(ValueError):
            self.repo.create(owner_id=" ", ttl=timedelta(minutes=1), now=self.now)


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.persistence.sqlite_users import SQLiteUserRepository
from backend.app.persistence.sqlite_sessions import SQLiteSessionRepository


class SQLiteUserRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "users.sqlite3"
        self.repo = SQLiteUserRepository(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_first_account_bootstrap_is_one_time_and_returns_recovery_codes(self):
        user, codes = self.repo.bootstrap_first_user(
            "owner@example.com", "strong owner password", recovery_code_count=3,
        )
        self.assertEqual(self.repo.count_users(), 1)
        self.assertEqual(len(codes), 3)
        self.assertEqual(
            self.repo.authenticate("owner@example.com", "strong owner password").user_id,
            user.user_id,
        )
        self.assertTrue(self.repo.reset_password_with_recovery(
            "owner@example.com", codes[0], "new owner password",
        ))
        with self.assertRaises(ValueError):
            self.repo.bootstrap_first_user("other@example.com", "another password")

    def test_create_and_authenticate_normalized_email(self):
        user = self.repo.create_user(" Person@Example.com ", "strong test password")
        self.assertEqual(user.email, "person@example.com")
        authenticated = self.repo.authenticate("PERSON@example.com", "strong test password")
        self.assertEqual(authenticated.user_id, user.user_id)

    def test_wrong_password_and_unknown_user_fail(self):
        self.repo.create_user("person@example.com", "correct password")
        self.assertIsNone(self.repo.authenticate("person@example.com", "wrong password"))
        self.assertIsNone(self.repo.authenticate("missing@example.com", "wrong password"))

    def test_duplicate_email_and_invalid_email_are_rejected(self):
        self.repo.create_user("person@example.com", "password")
        with self.assertRaises(ValueError):
            self.repo.create_user("PERSON@example.com", "another password")
        with self.assertRaises(ValueError):
            self.repo.create_user("not-an-email", "password")

    def test_disabled_user_cannot_authenticate(self):
        user = self.repo.create_user("person@example.com", "correct password")
        self.assertTrue(self.repo.disable_user(
            user.user_id, now=datetime(2026, 12, 24, tzinfo=timezone.utc),
        ))
        self.assertIsNone(self.repo.authenticate("person@example.com", "correct password"))

    def test_persistent_login_lockout_blocks_repeated_failures_and_expires(self):
        repo = SQLiteUserRepository(
            self.path,
            max_failed_attempts=2,
            lockout_duration=timedelta(minutes=5),
        )
        user = repo.create_user("locked@example.com", "correct password")
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        self.assertIsNone(repo.authenticate("locked@example.com", "wrong", now=now))
        self.assertIsNone(repo.authenticate("locked@example.com", "wrong", now=now))
        self.assertIsNone(repo.authenticate("locked@example.com", "correct password", now=now))
        self.assertEqual(
            repo.authenticate(
                "locked@example.com",
                "correct password",
                now=now + timedelta(minutes=5),
            ).user_id,
            user.user_id,
        )

    def test_ip_throttle_limits_repeated_failures_across_accounts(self):
        repo = SQLiteUserRepository(
            self.path,
            max_failed_attempts=10,
            max_ip_failed_attempts=2,
            ip_lockout_duration=timedelta(minutes=5),
        )
        repo.create_user("first@example.com", "first password")
        second = repo.create_user("second@example.com", "second password")
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        repo.authenticate("first@example.com", "wrong", now=now, client_ip="192.0.2.10")
        repo.authenticate("first@example.com", "wrong", now=now, client_ip="192.0.2.10")
        self.assertIsNone(repo.authenticate(
            "second@example.com", "second password", now=now, client_ip="192.0.2.10",
        ))
        self.assertEqual(
            repo.authenticate(
                "second@example.com",
                "second password",
                now=now + timedelta(minutes=5),
                client_ip="192.0.2.10",
            ).user_id,
            second.user_id,
        )

    def test_recovery_code_resets_password_once_and_revokes_sessions(self):
        user = self.repo.create_user("recover@example.com", "old password")
        codes = self.repo.issue_recovery_codes(user.user_id, count=2)
        sessions = SQLiteSessionRepository(self.path)
        session = sessions.create(
            owner_id=user.user_id,
            ttl=timedelta(hours=1),
            now=datetime(2026, 12, 24, tzinfo=timezone.utc),
        )
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        self.assertTrue(self.repo.reset_password_with_recovery(
            "recover@example.com", codes[0], "new password", now=now,
        ))
        self.assertIsNone(sessions.verify(session.raw_token, now=now))
        self.assertIsNone(self.repo.authenticate("recover@example.com", "old password", now=now))
        self.assertEqual(
            self.repo.authenticate("recover@example.com", "new password", now=now).user_id,
            user.user_id,
        )
        self.assertFalse(self.repo.reset_password_with_recovery(
            "recover@example.com", codes[0], "third password", now=now,
        ))

    def test_regenerating_recovery_codes_invalidates_unused_previous_codes(self):
        user = self.repo.create_user("codes@example.com", "password")
        old_code = self.repo.issue_recovery_codes(user.user_id, count=1)[0]
        new_code = self.repo.issue_recovery_codes(user.user_id, count=1)[0]
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        self.assertFalse(self.repo.reset_password_with_recovery(
            "codes@example.com", old_code, "new password", now=now,
        ))
        self.assertTrue(self.repo.reset_password_with_recovery(
            "codes@example.com", new_code, "new password", now=now,
        ))

    def test_recovery_codes_require_existing_enabled_account(self):
        with self.assertRaises(ValueError):
            self.repo.issue_recovery_codes("missing", count=1)
        with self.assertRaises(ValueError):
            self.repo.issue_recovery_codes("missing", count=0)

    def test_user_lookup_is_scoped_by_user_id(self):
        user = self.repo.create_user("person@example.com", "password")
        self.assertEqual(self.repo.get_by_id(user.user_id).email, user.email)
        self.assertIsNone(self.repo.get_by_id("not-a-user"))

    def test_memory_database_is_rejected(self):
        with self.assertRaises(ValueError):
            SQLiteUserRepository(":memory:")


if __name__ == "__main__":
    unittest.main()

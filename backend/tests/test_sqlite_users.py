import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from backend.app.persistence.sqlite_users import SQLiteUserRepository


class SQLiteUserRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "users.sqlite3"
        self.repo = SQLiteUserRepository(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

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

    def test_user_lookup_is_scoped_by_user_id(self):
        user = self.repo.create_user("person@example.com", "password")
        self.assertEqual(self.repo.get_by_id(user.user_id).email, user.email)
        self.assertIsNone(self.repo.get_by_id("not-a-user"))

    def test_memory_database_is_rejected(self):
        with self.assertRaises(ValueError):
            SQLiteUserRepository(":memory:")


if __name__ == "__main__":
    unittest.main()

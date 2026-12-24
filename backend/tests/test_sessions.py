import unittest
from datetime import datetime, timedelta, timezone

from backend.app.identity.sessions import (
    digest_session_token,
    issue_session_token,
    verify_session_token,
)


class SessionTokenTests(unittest.TestCase):
    def test_issued_token_is_random_and_verifiable(self):
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        first = issue_session_token(ttl=timedelta(minutes=15), now=now)
        second = issue_session_token(ttl=timedelta(minutes=15), now=now)
        self.assertNotEqual(first.raw_token, second.raw_token)
        self.assertNotEqual(first.token_digest, second.token_digest)
        self.assertTrue(verify_session_token(
            first.raw_token, first.token_digest,
            expires_at=first.expires_at, now=now,
        ))

    def test_wrong_token_and_expired_token_fail(self):
        now = datetime(2026, 12, 24, tzinfo=timezone.utc)
        issued = issue_session_token(ttl=timedelta(minutes=1), now=now)
        self.assertFalse(verify_session_token(
            "wrong", issued.token_digest, expires_at=issued.expires_at, now=now,
        ))
        self.assertFalse(verify_session_token(
            issued.raw_token, issued.token_digest,
            expires_at=issued.expires_at, now=now + timedelta(minutes=1),
        ))

    def test_digest_is_deterministic(self):
        self.assertEqual(digest_session_token("token"), digest_session_token("token"))

    def test_invalid_lifetime_and_naive_timestamps_are_rejected(self):
        with self.assertRaises(ValueError):
            issue_session_token(ttl=timedelta(seconds=0))
        with self.assertRaises(ValueError):
            issue_session_token(
                ttl=timedelta(minutes=1),
                now=datetime(2026, 12, 24),
            )


if __name__ == "__main__":
    unittest.main()

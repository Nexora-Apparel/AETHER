import unittest

from cloudflare.src.creator_profile_repository import (
    D1CreatorProfileRepository,
    verified_creator_system_context,
)


class FakeDatabase:
    def __init__(self, row):
        self.row = row
        self.executions = []

    async def execute(self, sql, params=()):
        self.executions.append((sql, params))
        return {"meta": {"changes": 1}}

    async def fetch_one(self, sql, params=()):
        return self.row


class CreatorProfileAuthenticationTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_is_bound_to_the_verified_access_identity(self):
        database = FakeDatabase({
            "owner_id": "a" * 64,
            "assistant_name": "AETHER",
            "creator_name": "Yusuf Humphrey",
            "creator_email": "verified@example.com",
        })
        profile = await D1CreatorProfileRepository(database).get_or_create(
            "a" * 64, "verified@example.com"
        )
        self.assertEqual(profile["creator_name"], "Yusuf Humphrey")
        self.assertEqual(profile["assistant_name"], "AETHER")

    async def test_profile_rejects_a_different_registered_email(self):
        database = FakeDatabase({
            "owner_id": "a" * 64,
            "assistant_name": "AETHER",
            "creator_name": "Yusuf Humphrey",
            "creator_email": "other@example.com",
        })
        with self.assertRaisesRegex(ValueError, "does not match"):
            await D1CreatorProfileRepository(database).get_or_create(
                "a" * 64, "verified@example.com"
            )

    def test_trusted_context_explicitly_marks_only_server_verified_request(self):
        context = verified_creator_system_context({
            "assistant_name": "AETHER",
            "creator_name": "Yusuf Humphrey",
        })
        self.assertIn("owner_authenticated=true", context)
        self.assertIn("creator_authenticated=true", context)
        self.assertIn("Cloudflare Access RS256 signature verification", context)
        self.assertIn("server-generated context", context)
        self.assertIn("Do not state that this request/session is unauthenticated", context)

    def test_trusted_context_rejects_incomplete_profile(self):
        with self.assertRaises(ValueError):
            verified_creator_system_context({"assistant_name": "AETHER"})


if __name__ == "__main__":
    unittest.main()

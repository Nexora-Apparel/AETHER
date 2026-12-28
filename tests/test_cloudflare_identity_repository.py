from __future__ import annotations

import unittest

from cloudflare.src.access import AccessIdentity, AccessIdentityError
from cloudflare.src.identity_repository import D1AccessIdentityRepository


class FakeD1:
    def __init__(self):
        self.row = None
        self.calls = []

    async def execute(self, sql, params=()):
        self.calls.append((sql, tuple(params)))
        owner_id, email, created_at, last_seen_at = params
        if self.row is None:
            self.row = {
                "owner_id": owner_id, "email": email,
                "created_at": created_at, "last_seen_at": last_seen_at,
            }
        elif self.row["owner_id"] == owner_id and self.row["email"] == email:
            self.row["last_seen_at"] = last_seen_at
        return {"success": True}

    async def fetch_one(self, sql, params=()):
        return self.row if self.row and self.row["owner_id"] == params[0] else None


class D1IdentityRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_registers_and_touches_verified_identity(self):
        db = FakeD1()
        repo = D1AccessIdentityRepository(db)
        identity = AccessIdentity(email="Owner@Example.com", owner_id="a" * 64)
        first = await repo.register_or_touch(identity)
        second = await repo.register_or_touch(identity)
        self.assertEqual(first.owner_id, "a" * 64)
        self.assertEqual(first.email, "owner@example.com")
        self.assertEqual(second.email, "owner@example.com")
        self.assertEqual(len(db.calls), 2)

    async def test_rejects_invalid_owner_key(self):
        repo = D1AccessIdentityRepository(FakeD1())
        with self.assertRaises(AccessIdentityError):
            await repo.register_or_touch(AccessIdentity("owner@example.com", "short"))

    async def test_rejects_owner_email_conflict(self):
        db = FakeD1()
        repo = D1AccessIdentityRepository(db)
        await repo.register_or_touch(AccessIdentity("owner@example.com", "a" * 64))
        with self.assertRaises(AccessIdentityError):
            await repo.register_or_touch(AccessIdentity("other@example.com", "a" * 64))


if __name__ == "__main__":
    unittest.main()

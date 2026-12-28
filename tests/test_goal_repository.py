from __future__ import annotations

import unittest

from cloudflare.src.goal_repository import D1GoalRepository, GOAL_CATALOG


class FakeDatabase:
    def __init__(self):
        self.calls = []
        self.rows = []
        self.changes = 1
        self.status = "active"

    async def batch(self, statements):
        self.calls.append(("batch", statements))
        return [{"success": True, "meta": {"changes": 1}} for _ in statements]

    async def fetch_all(self, sql, params=()):
        self.calls.append(("fetch_all", sql, tuple(params)))
        return self.rows

    async def execute(self, sql, params=()):
        self.calls.append(("execute", sql, tuple(params)))
        self.status = params[0] if params else self.status
        return {"success": True, "meta": {"changes": self.changes}}

    async def fetch_one(self, sql, params=()):
        self.calls.append(("fetch_one", sql, tuple(params)))
        return {"goal_id": params[1], "status": self.status, "version": 2}


class GoalRepositoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.repository = D1GoalRepository(self.db)

    async def test_catalog_seeds_every_goal_for_authenticated_owner(self):
        await self.repository.ensure_catalog("owner-a")
        kind, statements = self.db.calls[0]
        self.assertEqual(kind, "batch")
        self.assertEqual(len(statements), len(GOAL_CATALOG))
        self.assertTrue(all("INSERT OR IGNORE INTO project_goals" in sql for sql, _ in statements))
        self.assertTrue(all(params[0] == "owner-a" for _, params in statements))

    async def test_list_is_owner_scoped_and_seeds_first(self):
        self.db.rows = [{"goal_id": "durable_memory", "status": "active"}]
        result = await self.repository.list_for_owner("owner-a")
        self.assertEqual(result[0]["goal_id"], "durable_memory")
        self.assertIn("WHERE owner_id = ?", self.db.calls[-1][1])
        self.assertEqual(self.db.calls[-1][2], ("owner-a",))

    async def test_status_update_uses_owner_and_optimistic_version(self):
        result = await self.repository.update_status(
            "owner-a", "durable_memory", "completed", 3
        )
        update_call = next(call for call in self.db.calls if call[0] == "execute")
        self.assertIn("owner_id = ? AND goal_id = ? AND version = ?", update_call[1])
        self.assertEqual(update_call[2][2:], ("owner-a", "durable_memory", 3))
        self.assertEqual(result["status"], "completed")

    async def test_stale_version_returns_none(self):
        self.db.changes = 0
        result = await self.repository.update_status(
            "owner-a", "durable_memory", "paused", 1
        )
        self.assertIsNone(result)

    async def test_invalid_status_is_rejected(self):
        with self.assertRaises(ValueError):
            await self.repository.update_status("owner-a", "x", "deleted", 1)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from cloudflare.src.plugin_repository import D1PluginRepository


class FakeDatabase:
    def __init__(self):
        self.calls = []
        self.row = None
        self.changes = 1

    async def fetch_all(self, sql, params=()):
        self.calls.append(("fetch_all", sql, tuple(params)))
        return []

    async def fetch_one(self, sql, params=()):
        self.calls.append(("fetch_one", sql, tuple(params)))
        return self.row

    async def execute(self, sql, params=()):
        self.calls.append(("execute", sql, tuple(params)))
        return {"success": True, "meta": {"changes": self.changes}}


class PluginRepositoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = FakeDatabase()
        self.repository = D1PluginRepository(self.db)

    async def test_installation_is_owner_scoped_and_permissions_are_normalized(self):
        await self.repository.set_installation(
            "owner-1", "calculator", enabled=True,
            granted_permissions=["memory.read", "memory.read"],
        )
        sql, params = self.db.calls[-1][1], self.db.calls[-1][2]
        self.assertIn("ON CONFLICT(owner_id, plugin_id)", sql)
        self.assertEqual(params[:3], ("owner-1", "calculator", 1))
        self.assertEqual(params[3], '["memory.read"]')

    async def test_installation_lookup_scopes_by_owner(self):
        self.db.row = {
            "plugin_id": "calculator", "enabled": 1,
            "granted_permissions": '["calculator.use"]',
            "installed_at": "now", "updated_at": "now",
        }
        result = await self.repository.get_for_owner("owner-1", "calculator")
        self.assertEqual(result.plugin_id, "calculator")
        self.assertTrue(result.enabled)
        self.assertEqual(result.granted_permissions, ("calculator.use",))
        self.assertEqual(self.db.calls[-1][2], ("owner-1", "calculator"))

    async def test_approval_is_bound_to_exact_arguments(self):
        approval_id = await self.repository.create_approval(
            "owner-1", "files", "delete_file", {"path": "notes.txt"}
        )
        sql, params = self.db.calls[-1][1], self.db.calls[-1][2]
        self.assertIn("'pending'", sql)
        self.assertEqual(params[0], approval_id)
        self.assertEqual(len(params[4]), 64)

    async def test_approval_decision_is_owner_scoped_and_expires(self):
        approved = await self.repository.decide_approval(
            "owner-1", "approval-1", approved=True
        )
        self.assertTrue(approved)
        sql, params = self.db.calls[-1][1], self.db.calls[-1][2]
        self.assertIn("owner_id = ?", sql)
        self.assertIn("expires_at > ?", sql)
        self.assertEqual(params[2:4], ("approval-1", "owner-1"))

    async def test_approval_consumption_is_one_time_and_argument_bound(self):
        consumed = await self.repository.consume_approval(
            "owner-1", "approval-1", "files", "delete_file", {"path": "notes.txt"}
        )
        self.assertTrue(consumed)
        sql, params = self.db.calls[-1][1], self.db.calls[-1][2]
        self.assertIn("status = 'approved'", sql)
        self.assertIn("arguments_hash = ?", sql)
        self.assertEqual(params[:4], ("approval-1", "owner-1", "files", "delete_file"))

    async def test_execution_events_reject_invalid_status(self):
        with self.assertRaises(ValueError):
            await self.repository.record_execution("owner-1", "files", "delete_file", "unknown")

    async def test_execution_events_are_bounded_and_recorded(self):
        event_id = await self.repository.record_execution(
            "owner-1", "files", "read_file", "succeeded", "x" * 800
        )
        self.assertTrue(event_id)
        self.assertEqual(len(self.db.calls[-1][2][5]), 500)


if __name__ == "__main__":
    unittest.main()

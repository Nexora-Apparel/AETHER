from __future__ import annotations

import unittest

from cloudflare.src.d1 import D1Database


class FakeStatement:
    def __init__(self, owner, sql, params=()):
        self.owner = owner
        self.sql = sql
        self.params = tuple(params)

    def bind(self, *params):
        return FakeStatement(self.owner, self.sql, params)

    async def run(self):
        self.owner.calls.append(("run", self.sql, self.params))
        return {"success": True, "meta": {"changes": 1}}

    async def all(self):
        self.owner.calls.append(("all", self.sql, self.params))
        return type("Result", (), {"results": [{"id": "task-1"}]})()

    async def first(self):
        self.owner.calls.append(("first", self.sql, self.params))
        return {"id": "task-1"} if self.owner.has_row else None


class FakeD1Binding:
    def __init__(self):
        self.calls = []
        self.has_row = True

    def prepare(self, sql):
        return FakeStatement(self, sql)

    async def batch(self, statements):
        self.calls.append(("batch", [(item.sql, item.params) for item in statements]))
        return [{"meta": {"changes": 1}} for _ in statements]


class D1DatabaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.binding = FakeD1Binding()
        self.db = D1Database(self.binding)

    async def test_batch_uses_prepared_statements_and_returns_results(self):
        results = await self.db.batch([
            ("INSERT INTO tasks(task_id) VALUES (?)", ("task-1",)),
            ("INSERT INTO task_events(event_id) VALUES (?)", ("event-1",)),
        ])
        self.assertEqual(len(results), 2)
        self.assertEqual(self.binding.calls[-1][0], "batch")
        self.assertEqual(
            self.binding.calls[-1][1][0],
            ("INSERT INTO tasks(task_id) VALUES (?)", ("task-1",)),
        )

    async def test_batch_rejects_empty_statement_list(self):
        with self.assertRaises(ValueError):
            await self.db.batch([])

    async def test_execute_uses_bound_parameters(self):
        result = await self.db.execute(
            "INSERT INTO tasks(task_id, owner_id) VALUES (?, ?)",
            ("task-1", "owner-1"),
        )
        self.assertTrue(result["success"])
        self.assertEqual(
            self.binding.calls[-1],
            ("run", "INSERT INTO tasks(task_id, owner_id) VALUES (?, ?)", ("task-1", "owner-1")),
        )

    async def test_fetch_all_returns_rows(self):
        rows = await self.db.fetch_all(
            "SELECT task_id FROM tasks WHERE owner_id = ?", ("owner-1",)
        )
        self.assertEqual(rows, [{"id": "task-1"}])

    async def test_fetch_one_returns_none_for_missing_row(self):
        self.binding.has_row = False
        row = await self.db.fetch_one(
            "SELECT task_id FROM tasks WHERE task_id = ?", ("missing",)
        )
        self.assertIsNone(row)

    async def test_rejects_empty_sql(self):
        with self.assertRaises(ValueError):
            await self.db.fetch_all("  ")

    async def test_does_not_require_binding_when_no_parameters(self):
        await self.db.fetch_all("SELECT 1")
        self.assertEqual(self.binding.calls[-1], ("all", "SELECT 1", ()))


if __name__ == "__main__":
    unittest.main()

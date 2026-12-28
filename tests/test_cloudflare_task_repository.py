from __future__ import annotations

import unittest

from cloudflare.src.task_state import TaskStatus, TaskVersionConflict
from cloudflare.src.task_repository import D1TaskRepository


class FakeD1:
    def __init__(self):
        self.rows = {}
        self.events = {}
        self.batches = []

    async def batch(self, statements):
        statements = list(statements)
        self.batches.append(statements)
        results = []
        for sql, params in statements:
            if sql.lstrip().startswith("INSERT INTO tasks"):
                (task_id, owner_id, title, data_class, status, version,
                 created_at, updated_at) = params
                self.rows[task_id] = {
                    "task_id": task_id, "owner_id": owner_id, "title": title,
                    "data_class": data_class, "status": status, "version": version,
                    "created_at": created_at, "updated_at": updated_at,
                }
                results.append({"meta": {"changes": 1}})
            elif sql.lstrip().startswith("INSERT INTO task_events"):
                event_id, task_id, from_status, to_status, occurred_at, reason = params[:6]
                self.events.setdefault(task_id, []).append({
                    "event_id": event_id, "task_id": task_id,
                    "from_status": from_status, "to_status": to_status,
                    "occurred_at": occurred_at, "reason": reason,
                })
                results.append({"meta": {"changes": 1}})
            elif sql.lstrip().startswith("UPDATE tasks"):
                status, version, updated_at, task_id, owner_id, expected = params
                row = self.rows.get(task_id)
                changed = bool(row and row["owner_id"] == owner_id and row["version"] == expected)
                if changed:
                    row.update(status=status, version=version, updated_at=updated_at)
                results.append({"meta": {"changes": int(changed)}})
            else:
                results.append({"meta": {"changes": 0}})
        return results

    async def fetch_one(self, sql, params=()):
        task_id, owner_id = params
        row = self.rows.get(task_id)
        return dict(row) if row and row["owner_id"] == owner_id else None

    async def fetch_all(self, sql, params=()):
        task_id = params[0]
        return list(self.events.get(task_id, []))

    async def execute(self, sql, params=()):
        return {"meta": {"changes": 0}}


class D1TaskRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_persists_task_and_initial_event_atomically(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("  Build AETHER  ", owner_id="owner-1")
        self.assertEqual(task.title, "Build AETHER")
        self.assertEqual(len(db.batches), 1)
        self.assertEqual(len(db.batches[0]), 2)
        self.assertEqual(db.rows[task.task_id]["owner_id"], "owner-1")
        self.assertEqual(len(db.events[task.task_id]), 1)

    async def test_get_is_owner_scoped_and_reconstructs_events(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Private task", owner_id="owner-1")
        loaded = await repo.get(task.task_id, owner_id="owner-1")
        self.assertEqual(loaded.task_id, task.task_id)
        self.assertEqual(loaded.events[0].to_status, TaskStatus.QUEUED)
        self.assertIsNone(await repo.get(task.task_id, owner_id="owner-2"))

    async def test_transition_updates_version_and_appends_event(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Transition me", owner_id="owner-1")
        updated = await repo.transition(
            task.task_id, TaskStatus.PLANNING, owner_id="owner-1",
            expected_version=task.version, reason="worker claimed",
        )
        self.assertEqual(updated.status, TaskStatus.PLANNING)
        self.assertEqual(updated.version, task.version + 1)
        self.assertEqual(len(db.events[task.task_id]), 2)

    async def test_transition_rejects_stale_version(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Stale transition", owner_id="owner-1")
        await repo.transition(
            task.task_id, TaskStatus.PLANNING, owner_id="owner-1",
            expected_version=task.version,
        )
        with self.assertRaises(TaskVersionConflict):
            await repo.transition(
                task.task_id, TaskStatus.CANCELLED, owner_id="owner-1",
                expected_version=task.version,
            )


if __name__ == "__main__":
    unittest.main()

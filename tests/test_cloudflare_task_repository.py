from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from cloudflare.src.task_state import TaskStatus, TaskVersionConflict
from cloudflare.src.task_repository import D1TaskRepository, TaskLeaseError


class FakeD1:
    def __init__(self):
        self.rows = {}
        self.events = {}
        self.batches = []
        self.inputs = {}
        self.results = {}
        self.budget = {}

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
            elif sql.lstrip().startswith("INSERT INTO scheduled_task_budget"):
                budget_day, updated_at, maximum = params
                current = self.budget.get(budget_day, 0)
                changed = current < maximum
                if changed:
                    self.budget[budget_day] = current + 1
                results.append({"meta": {"changes": int(changed)}})
            elif sql.lstrip().startswith("INSERT INTO task_results"):
                owner_id, nonce, ciphertext, created_at, task_id, task_owner = params
                task = self.rows.get(task_id)
                existing = self.results.get(task_id)
                changed = bool(
                    task and task["owner_id"] == task_owner == owner_id
                    and (existing is None or existing["owner_id"] == owner_id)
                )
                if changed:
                    self.results[task_id] = {
                        "task_id": task_id, "owner_id": owner_id, "nonce": nonce,
                        "result_ciphertext": ciphertext, "created_at": created_at,
                    }
                results.append({"meta": {"changes": int(changed)}})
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
        if "FROM task_inputs" in sql:
            row = self.inputs.get(task_id)
        elif "FROM task_results" in sql:
            row = self.results.get(task_id)
        else:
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

    async def test_get_input_decrypts_only_owner_scoped_ciphertext(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Encrypted instruction", owner_id="owner-1")
        db.inputs[task.task_id] = {
            "owner_id": "owner-1", "nonce": b"n" * 12,
            "instruction_ciphertext": b"ciphertext-and-tag",
        }
        with patch(
            "cloudflare.src.task_repository.decrypt_task_input",
            new_callable=AsyncMock,
        ) as decrypt:
            decrypt.return_value = "Do the approved task"
            result = await repo.get_input(
                task.task_id, owner_id="owner-1", encryption_key="encoded-key"
            )
            self.assertEqual(result, "Do the approved task")
            decrypt.assert_awaited_once_with(
                b"n" * 12, b"ciphertext-and-tag", key_b64="encoded-key",
                owner_id="owner-1", task_id=task.task_id,
            )
            self.assertIsNone(await repo.get_input(
                task.task_id, owner_id="owner-2", encryption_key="encoded-key"
            ))
            self.assertEqual(decrypt.await_count, 1)

    async def test_scheduled_task_budget_is_atomic_and_resets_by_utc_day(self):
        repo = D1TaskRepository(FakeD1())
        now = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
        reservations = [
            await repo.reserve_scheduled_slot(now=now + timedelta(minutes=index))
            for index in range(6)
        ]
        self.assertEqual(reservations, [True, True, True, True, True, False])
        next_day = await repo.reserve_scheduled_slot(now=now + timedelta(days=1))
        self.assertTrue(next_day)

    async def test_scheduled_task_budget_rejects_unsafe_limits_and_naive_time(self):
        repo = D1TaskRepository(FakeD1())
        with self.assertRaises(ValueError):
            await repo.reserve_scheduled_slot(max_per_day=6)
        with self.assertRaises(ValueError):
            await repo.reserve_scheduled_slot(now=datetime(2026, 12, 28, 12, 0))

    async def test_task_result_is_encrypted_and_owner_scoped(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Private output", owner_id="owner-1")
        with patch(
            "cloudflare.src.task_repository.encrypt_task_input",
            new=AsyncMock(return_value=(b"result-nonce", b"encrypted-result")),
        ) as encrypt:
            await repo.save_result(
                task.task_id, "Sensitive generated report", owner_id="owner-1",
                encryption_key="encoded-key",
            )
        encrypt.assert_awaited_once_with(
            "Sensitive generated report", key_b64="encoded-key",
            owner_id="owner-1", task_id=f"result:{task.task_id}",
        )
        stored = db.results[task.task_id]
        self.assertEqual(stored["result_ciphertext"], b"encrypted-result")
        self.assertNotIn("Sensitive generated report", repr(stored))
        with patch(
            "cloudflare.src.task_repository.decrypt_task_input",
            new=AsyncMock(return_value="Sensitive generated report"),
        ) as decrypt:
            result = await repo.get_result(
                task.task_id, owner_id="owner-1", encryption_key="encoded-key"
            )
            self.assertEqual(result, "Sensitive generated report")
            decrypt.assert_awaited_once_with(
                b"result-nonce", b"encrypted-result", key_b64="encoded-key",
                owner_id="owner-1", task_id=f"result:{task.task_id}",
            )
            self.assertIsNone(await repo.get_result(
                task.task_id, owner_id="owner-2", encryption_key="encoded-key"
            ))
            self.assertEqual(decrypt.await_count, 1)

    async def test_result_write_rejects_another_owners_task(self):
        db = FakeD1()
        repo = D1TaskRepository(db)
        task = await repo.create("Owner-bound output", owner_id="owner-1")
        with patch(
            "cloudflare.src.task_repository.encrypt_task_input",
            new=AsyncMock(return_value=(b"nonce", b"ciphertext")),
        ):
            with self.assertRaises(TaskLeaseError):
                await repo.save_result(
                    task.task_id, "must not be attached", owner_id="owner-2",
                    encryption_key="encoded-key",
                )
        self.assertNotIn(task.task_id, db.results)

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

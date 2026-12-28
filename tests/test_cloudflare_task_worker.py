from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from cloudflare.src.task_repository import TaskLeaseClaim
from cloudflare.src.task_state import TaskRecord, TaskStatus
from cloudflare.src.task_worker import D1TaskRunner, TaskRunOutcome, MODEL_ID


class FakeTaskRepository:
    def __init__(self, *, instruction="Prepare a concise project report"):
        queued = TaskRecord.create("Prepare report")
        self.task = queued.transition(
            TaskStatus.PLANNING, expected_version=queued.version, reason="claimed"
        )
        self.instruction = instruction
        self.claimed = False
        self.saved_result = None
        self.released = False
        self.budget_available = True
        self.token = "lease-token"
        self.now = datetime.now(timezone.utc)
        self.claim = TaskLeaseClaim(
            task=self.task,
            owner_id="owner-1",
            worker_id="test-worker",
            token=self.token,
            expires_at=self.now + timedelta(minutes=2),
        )

    async def claim_next(self, worker_id, *, lease_ttl):
        if self.claimed:
            return None
        self.claimed = True
        return self.claim

    async def reserve_scheduled_slot(self, *, max_per_day):
        return self.budget_available

    async def transition_claimed(
        self, task_id, target, *, owner_id, worker_id, token,
        expected_version, reason=None,
    ):
        if token != self.token or owner_id != "owner-1":
            raise RuntimeError("lease rejected")
        self.task = self.task.transition(
            target, expected_version=expected_version, reason=reason
        )
        return self.task

    async def get_input(self, task_id, *, owner_id, encryption_key):
        return self.instruction

    async def save_result(self, task_id, result, *, owner_id, encryption_key):
        self.saved_result = result

    async def get(self, task_id, *, owner_id):
        return self.task if owner_id == "owner-1" else None

    async def heartbeat(self, task_id, worker_id, token, *, lease_ttl):
        return self.now + lease_ttl

    async def release_claim(self, task_id, worker_id, token):
        self.released = token == self.token
        return self.released


class FakeAI:
    def __init__(self, content="Completed report draft", responses=None):
        self.content = content
        self.responses = list(responses or [])
        self.calls = []

    async def run(self, model, payload):
        self.calls.append((model, payload))
        if self.responses:
            return self.responses.pop(0)
        return {"choices": [{"message": {"content": self.content}}]}


class TaskWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_queue_does_not_call_model(self):
        repository = FakeTaskRepository()
        repository.claimed = True
        ai = FakeAI()
        runner = D1TaskRunner(repository, ai, "encoded-key")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.IDLE)
        self.assertEqual(ai.calls, [])

    async def test_daily_budget_exhaustion_releases_claim_without_model_call(self):
        repository = FakeTaskRepository()
        repository.budget_available = False
        ai = FakeAI()
        runner = D1TaskRunner(repository, ai, "encoded-key")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.WAITING_FOR_RESOURCE)
        self.assertTrue(repository.released)
        self.assertEqual(repository.task.status, TaskStatus.PLANNING)
        self.assertEqual(ai.calls, [])

    async def test_missing_runtime_resources_do_not_claim_task(self):
        repository = FakeTaskRepository()
        runner = D1TaskRunner(repository, None, "")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.WAITING_FOR_RESOURCE)
        self.assertFalse(repository.claimed)

    async def test_success_generates_encrypted_result_and_finishes_task(self):
        repository = FakeTaskRepository()
        ai = FakeAI()
        runner = D1TaskRunner(repository, ai, "encoded-key")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.SUCCEEDED)
        self.assertEqual(repository.task.status, TaskStatus.SUCCEEDED)
        self.assertEqual(repository.saved_result, "Completed report draft")
        self.assertTrue(repository.released)
        self.assertEqual(len(ai.calls), 1)
        model, payload = ai.calls[0]
        self.assertEqual(model, MODEL_ID)
        self.assertEqual(payload["max_tokens"], 1024)
        system_prompt = payload["messages"][0]["content"]
        self.assertIn("Never claim", system_prompt)
        self.assertIn("external action", system_prompt)
        self.assertIn("Prepare a concise project report", payload["messages"][1]["content"])

    async def test_registered_calculator_runs_once_then_model_finishes_artifact(self):
        tool_response = {
            "choices": [{
                "message": {
                    "tool_calls": [{
                        "id": "call-1",
                        "type": "function",
                        "function": {
                            "name": "calculator_calculate",
                            "arguments": "{\"expression\":\"(19 * 8) + 4\"}",
                        },
                    }],
                },
            }],
        }
        final_response = {
            "choices": [{"message": {"content": "The calculated result is 156."}}],
        }
        repository = FakeTaskRepository(instruction="Calculate (19 * 8) + 4")
        ai = FakeAI(responses=[tool_response, final_response])
        runner = D1TaskRunner(repository, ai, "encoded-key")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.SUCCEEDED)
        self.assertEqual(repository.saved_result, "The calculated result is 156.")
        self.assertEqual(len(ai.calls), 2)
        self.assertEqual(ai.calls[0][1]["tools"][0]["function"]["name"], "calculator_calculate")
        tool_message = ai.calls[1][1]["messages"][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertIn('"result": "156"', tool_message["content"])

    async def test_missing_instruction_uses_task_title(self):
        repository = FakeTaskRepository(instruction=None)
        ai = FakeAI()
        runner = D1TaskRunner(repository, ai, "encoded-key")
        self.assertEqual(await runner.run_once(), TaskRunOutcome.SUCCEEDED)
        self.assertIn("Prepare report", ai.calls[0][1]["messages"][1]["content"])

    async def test_model_failure_defers_task_without_false_success(self):
        class FailingAI:
            async def run(self, model, payload):
                raise RuntimeError("provider unavailable")

        repository = FakeTaskRepository()
        runner = D1TaskRunner(repository, FailingAI(), "encoded-key")
        outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.WAITING_FOR_RESOURCE)
        self.assertEqual(repository.task.status, TaskStatus.WAITING_FOR_RESOURCE)
        self.assertIsNone(repository.saved_result)
        self.assertTrue(repository.released)

    async def test_lost_lease_cancels_inflight_model_call(self):
        started = asyncio.Event()
        cancelled = asyncio.Event()

        class SlowAI:
            async def run(self, model, payload):
                started.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        repository = FakeTaskRepository()

        async def lost_heartbeat(*args, **kwargs):
            return None

        repository.heartbeat = lost_heartbeat
        runner = D1TaskRunner(repository, SlowAI(), "encoded-key")
        with patch("cloudflare.src.task_worker.HEARTBEAT_INTERVAL_SECONDS", 0):
            outcome = await runner.run_once()
        self.assertEqual(outcome, TaskRunOutcome.LEASE_LOST)
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(repository.saved_result)


if __name__ == "__main__":
    unittest.main()

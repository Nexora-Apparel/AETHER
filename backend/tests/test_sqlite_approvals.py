import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.app.persistence.sqlite_approvals import (
    ApprovalConflict,
    ApprovalError,
    ApprovalStatus,
    SQLiteApprovalRepository,
)
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import TaskStatus, TaskVersionConflict


class SQLiteApprovalRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "aether.sqlite3"
        self.tasks = SQLiteTaskRepository(self.database)
        self.task = self.tasks.create("approval task", owner_id="owner-a")
        self.task = self.tasks.transition(
            self.task.task_id, TaskStatus.PLANNING,
            owner_id="owner-a", expected_version=0,
        )
        self.task = self.tasks.transition(
            self.task.task_id, TaskStatus.WAITING_FOR_APPROVAL,
            owner_id="owner-a", expected_version=1,
        )
        self.approvals = SQLiteApprovalRepository(self.database)
        self.now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        self.arguments = {"target": "draft-1", "publish": True}

    def approve(self, record, *, owner_id="owner-a", now=None):
        return self.approvals.approve(
            record.approval_id,
            owner_id=owner_id,
            tool_name=record.tool_name,
            call_id=record.call_id,
            arguments=self.arguments,
            now=now,
        )

    def mark_task_running(self):
        self.task = self.tasks.transition(
            self.task.task_id,
            TaskStatus.RUNNING,
            owner_id="owner-a",
            expected_version=self.task.version,
        )

    def test_approval_is_bound_to_exact_tool_and_arguments_and_consumed_once(self):
        pending = self.approvals.request(
            self.task.task_id,
            owner_id="owner-a",
            tool_name="publish",
            call_id="call-1",
            arguments=self.arguments,
            now=self.now,
        )
        self.assertEqual(pending.status, ApprovalStatus.PENDING)
        approved = self.approve(pending, now=self.now + timedelta(seconds=1))
        self.assertEqual(approved.status, ApprovalStatus.APPROVED)
        self.mark_task_running()
        self.assertTrue(self.approvals.consume(
            self.task.task_id,
            owner_id="owner-a",
            tool_name="publish",
            call_id="call-1",
            arguments=self.arguments,
            now=self.now + timedelta(seconds=2),
        ))
        self.assertFalse(self.approvals.consume(
            self.task.task_id,
            owner_id="owner-a",
            tool_name="publish",
            call_id="call-1",
            arguments=self.arguments,
            now=self.now + timedelta(seconds=3),
        ))
        self.assertEqual(
            self.approvals.get(pending.approval_id, owner_id="owner-a").status,
            ApprovalStatus.CONSUMED,
        )

    def test_changed_arguments_cannot_reuse_an_approval(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-2", arguments=self.arguments, now=self.now,
        )
        self.approve(pending, now=self.now)
        self.mark_task_running()
        self.assertFalse(self.approvals.consume(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-2", arguments={"target": "different", "publish": True},
            now=self.now + timedelta(seconds=1),
        ))
        self.assertEqual(
            self.approvals.get(pending.approval_id, owner_id="owner-a").status,
            ApprovalStatus.APPROVED,
        )

    def test_approval_expires_and_cannot_be_consumed(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-3", arguments=self.arguments,
            ttl=timedelta(seconds=2), now=self.now,
        )
        self.assertIsNone(self.approve(
            pending, now=self.now + timedelta(seconds=3)
        ))
        self.assertEqual(
            self.approvals.get(pending.approval_id, owner_id="owner-a").status,
            ApprovalStatus.EXPIRED,
        )

    def test_rejection_is_terminal(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-4", arguments=self.arguments, now=self.now,
        )
        self.assertTrue(self.approvals.reject(pending.approval_id, owner_id="owner-a"))
        self.assertFalse(self.approvals.reject(pending.approval_id, owner_id="owner-a"))
        self.assertIsNone(self.approve(pending, now=self.now))

    def test_request_is_idempotent_for_same_call_but_rejects_changed_arguments(self):
        first = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-5", arguments=self.arguments, now=self.now,
        )
        again = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-5", arguments=self.arguments, now=self.now,
        )
        self.assertEqual(first.approval_id, again.approval_id)
        with self.assertRaises(ApprovalConflict):
            self.approvals.request(
                self.task.task_id, owner_id="owner-a", tool_name="publish",
                call_id="call-5", arguments={"target": "new"}, now=self.now,
            )

    def test_owner_scope_prevents_lookup_and_approval(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="call-6", arguments=self.arguments, now=self.now,
        )
        self.assertIsNone(self.approvals.get(pending.approval_id, owner_id="owner-b"))
        self.assertIsNone(self.approve(pending, owner_id="owner-b", now=self.now))

    def test_approval_cannot_be_requested_for_queued_task(self):
        queued = self.tasks.create("not started", owner_id="owner-a")
        with self.assertRaises(ApprovalError):
            self.approvals.request(
                queued.task_id,
                owner_id="owner-a",
                tool_name="publish",
                call_id="call-queued",
                arguments=self.arguments,
                now=self.now,
            )

    def test_atomic_approve_and_requeue_rolls_back_on_task_version_conflict(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="atomic-approve", arguments=self.arguments, now=self.now,
        )
        with self.assertRaises(TaskVersionConflict):
            self.approvals.approve_and_requeue(
                pending.approval_id,
                task_id=self.task.task_id,
                owner_id="owner-a",
                expected_task_version=999,
                tool_name="publish",
                call_id="atomic-approve",
                arguments=self.arguments,
                now=self.now,
            )
        self.assertEqual(
            self.approvals.get(pending.approval_id, owner_id="owner-a").status,
            ApprovalStatus.PENDING,
        )
        approved, queued = self.approvals.approve_and_requeue(
            pending.approval_id,
            task_id=self.task.task_id,
            owner_id="owner-a",
            expected_task_version=self.task.version,
            tool_name="publish",
            call_id="atomic-approve",
            arguments=self.arguments,
            now=self.now,
        )
        self.assertEqual(approved.status, ApprovalStatus.APPROVED)
        self.assertEqual(queued.status, TaskStatus.QUEUED)

    def test_concurrent_consumers_can_use_approval_only_once(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="concurrent-call", arguments=self.arguments, now=self.now,
        )
        self.approve(pending, now=self.now)
        self.mark_task_running()

        def consume_once(_):
            return self.approvals.consume(
                self.task.task_id,
                owner_id="owner-a",
                tool_name="publish",
                call_id="concurrent-call",
                arguments=self.arguments,
                now=self.now + timedelta(seconds=1),
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(consume_once, range(2)))
        self.assertEqual(sorted(outcomes), [False, True])

    def test_atomic_reject_cancels_task_and_records_rejection(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="atomic-reject", arguments=self.arguments, now=self.now,
        )
        rejected, cancelled = self.approvals.reject_and_cancel(
            pending.approval_id,
            task_id=self.task.task_id,
            owner_id="owner-a",
            expected_task_version=self.task.version,
            tool_name="publish",
            call_id="atomic-reject",
            arguments=self.arguments,
        )
        self.assertEqual(rejected.status, ApprovalStatus.REJECTED)
        self.assertEqual(cancelled.status, TaskStatus.CANCELLED)

    def test_atomic_cancel_revokes_all_unconsumed_approvals(self):
        pending = self.approvals.request(
            self.task.task_id, owner_id="owner-a", tool_name="publish",
            call_id="atomic-cancel", arguments=self.arguments, now=self.now,
        )
        cancelled = self.approvals.cancel_task_and_revoke(
            self.task.task_id,
            owner_id="owner-a",
            expected_task_version=self.task.version,
        )
        self.assertEqual(cancelled.status, TaskStatus.CANCELLED)
        self.assertEqual(
            self.approvals.get(pending.approval_id, owner_id="owner-a").status,
            ApprovalStatus.REJECTED,
        )

    def test_task_owner_is_required_when_requesting_approval(self):
        with self.assertRaises(ApprovalError):
            self.approvals.request(
                self.task.task_id, owner_id="owner-b", tool_name="publish",
                call_id="call-7", arguments=self.arguments, now=self.now,
            )


if __name__ == "__main__":
    unittest.main()

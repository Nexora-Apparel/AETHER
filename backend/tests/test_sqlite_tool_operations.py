import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import TaskStatus
from backend.app.persistence.sqlite_tool_operations import (
    SQLiteToolOperationRepository,
    ToolOperationConflict,
    ToolOperationError,
    ToolOperationIntegrityError,
    ToolOperationStatus,
)


class SQLiteToolOperationRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "operations.sqlite3"
        self.key = bytes(range(32))
        self.repository = SQLiteToolOperationRepository(self.database, self.key)
        self.tasks = SQLiteTaskRepository(self.database)
        self.task = self.tasks.create("external action", owner_id="owner-1")
        for target in (
            TaskStatus.PLANNING,
            TaskStatus.RUNNING,
            TaskStatus.WAITING_FOR_RESOURCE,
        ):
            self.task = self.tasks.transition(
                self.task.task_id,
                target,
                owner_id="owner-1",
                expected_version=self.task.version,
            )
        self.arguments = {"recipient": "customer-1", "amount": 25}
        self.identity = {
            "task_id": self.task.task_id,
            "owner_id": "owner-1",
            "tool_name": "send_payment",
            "call_id": "payment-call-1",
            "arguments": self.arguments,
        }

    def begin(self):
        return self.repository.begin(
            "aether-idempotency-1", **self.identity
        )

    def lookup(self):
        return self.repository.lookup(
            "aether-idempotency-1", **self.identity
        )

    def test_success_result_is_encrypted_and_replayed_without_reexecution(self):
        self.begin()
        completed = self.repository.complete(
            "aether-idempotency-1",
            "provider-confirmation-123",
            owner_id="owner-1",
        )
        self.assertEqual(completed.status, ToolOperationStatus.SUCCEEDED)
        self.assertEqual(completed.result, "provider-confirmation-123")

        with sqlite3.connect(self.database) as connection:
            row = connection.execute(
                "SELECT result_ciphertext FROM tool_operations WHERE idempotency_key = ?",
                ("aether-idempotency-1",),
            ).fetchone()
        self.assertNotIn(b"provider-confirmation-123", row[0])

        replay = self.lookup()
        self.assertEqual(replay.status, ToolOperationStatus.SUCCEEDED)
        self.assertEqual(replay.result, "provider-confirmation-123")

    def test_started_operation_is_marked_uncertain_not_reexecuted(self):
        self.begin()
        recovered = self.lookup()
        self.assertEqual(recovered.status, ToolOperationStatus.UNCERTAIN)
        with self.assertRaises(ToolOperationConflict):
            self.begin()

    def test_operator_can_confirm_not_executed_then_rearm_operation(self):
        self.begin()
        self.assertEqual(self.lookup().status, ToolOperationStatus.UNCERTAIN)
        retryable = self.repository.reconcile_not_executed(
            "aether-idempotency-1",
            owner_id="owner-1",
            expected_task_version=self.task.version,
        )
        self.assertEqual(retryable.status, ToolOperationStatus.RETRYABLE)
        restarted = self.begin()
        self.assertEqual(restarted.status, ToolOperationStatus.STARTED)

    def test_operator_can_confirm_success_and_store_verified_result(self):
        self.begin()
        self.lookup()
        reconciled = self.repository.reconcile_succeeded(
            "aether-idempotency-1",
            "verified at provider dashboard",
            owner_id="owner-1",
            expected_task_version=self.task.version,
        )
        self.assertEqual(reconciled.status, ToolOperationStatus.SUCCEEDED)
        self.assertEqual(self.lookup().result, "verified at provider dashboard")

    def test_reconciliation_rejects_stale_task_version(self):
        self.begin()
        self.lookup()
        with self.assertRaises(ToolOperationConflict):
            self.repository.reconcile_not_executed(
                "aether-idempotency-1",
                owner_id="owner-1",
                expected_task_version=self.task.version - 1,
            )

    def test_reconciliation_requires_explicit_task_version(self):
        self.begin()
        with self.assertRaises(TypeError):
            self.repository.reconcile_not_executed(
                "aether-idempotency-1", owner_id="owner-1"
            )

    def test_idempotency_key_cannot_be_rebound_to_other_arguments(self):
        self.begin()
        with self.assertRaises(ToolOperationConflict):
            self.repository.lookup(
                "aether-idempotency-1",
                **{**self.identity, "arguments": {"recipient": "other", "amount": 25}},
            )

    def test_owner_scope_and_wrong_encryption_key_fail_closed(self):
        self.begin()
        self.repository.complete(
            "aether-idempotency-1", "secret result", owner_id="owner-1"
        )
        with self.assertRaises(ToolOperationConflict):
            self.repository.lookup(
                "aether-idempotency-1",
                **{**self.identity, "owner_id": "owner-2"},
            )
        wrong_key = SQLiteToolOperationRepository(self.database, b"x" * 32)
        with self.assertRaises(ToolOperationIntegrityError):
            wrong_key.lookup("aether-idempotency-1", **self.identity)

    def test_list_for_task_is_owner_scoped(self):
        self.begin()
        records = self.repository.list_for_task(
            self.task.task_id, owner_id="owner-1"
        )
        self.assertEqual(len(records), 1)
        self.assertEqual(
            self.repository.list_for_task(self.task.task_id, owner_id="owner-2"),
            (),
        )


if __name__ == "__main__":
    unittest.main()

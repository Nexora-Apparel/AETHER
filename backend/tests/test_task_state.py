import unittest

from backend.app.tasks.state import (
    InvalidTaskTransition,
    TaskRecord,
    TaskStatus,
    TaskVersionConflict,
)


class TaskStateTests(unittest.TestCase):
    def test_task_creation_records_initial_event(self):
        task = TaskRecord.create("  Research a solution  ")
        self.assertEqual(task.title, "Research a solution")
        self.assertEqual(task.status, TaskStatus.QUEUED)
        self.assertEqual(task.version, 0)
        self.assertEqual(len(task.events), 1)

    def test_valid_execution_and_success_path(self):
        task = TaskRecord.create("Run checks")
        task = task.transition(TaskStatus.PLANNING, expected_version=0)
        task = task.transition(TaskStatus.RUNNING, expected_version=1)
        task = task.transition(TaskStatus.SUCCEEDED, expected_version=2)
        self.assertEqual(task.status, TaskStatus.SUCCEEDED)
        self.assertEqual(task.version, 3)
        self.assertEqual(len(task.events), 4)

    def test_approval_pause_and_resume_path(self):
        task = TaskRecord.create("Publish release")
        task = task.transition(TaskStatus.PLANNING, expected_version=0)
        task = task.transition(TaskStatus.WAITING_FOR_APPROVAL, expected_version=1)
        task = task.transition(TaskStatus.RUNNING, expected_version=2)
        self.assertEqual(task.status, TaskStatus.RUNNING)

    def test_terminal_task_cannot_be_restarted(self):
        task = TaskRecord.create("One-shot")
        task = task.transition(TaskStatus.CANCELLED, expected_version=0)
        with self.assertRaises(InvalidTaskTransition):
            task.transition(TaskStatus.RUNNING, expected_version=1)

    def test_stale_writer_is_rejected(self):
        task = TaskRecord.create("Concurrent updates")
        task = task.transition(TaskStatus.PLANNING, expected_version=0)
        with self.assertRaises(TaskVersionConflict):
            task.transition(TaskStatus.CANCELLED, expected_version=0)

    def test_empty_title_is_rejected(self):
        with self.assertRaises(ValueError):
            TaskRecord.create("  ")

    def test_invalid_transition_is_rejected(self):
        task = TaskRecord.create("No skipping")
        with self.assertRaises(InvalidTaskTransition):
            task.transition(TaskStatus.SUCCEEDED, expected_version=0)


if __name__ == "__main__":
    unittest.main()

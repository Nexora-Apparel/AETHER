import tempfile
import unittest
from pathlib import Path

from backend.app.models.contracts import MessageRole, ModelMessage, TextPart, ToolCall
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.orchestration.serialization import ConversationSerializationError
from backend.app.persistence.sqlite_checkpoints import SQLiteCheckpointRepository
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository


class AgentCheckpointStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.database = Path(self.temp_dir.name) / "agent.sqlite3"
        self.tasks = SQLiteTaskRepository(self.database)
        self.task = self.tasks.create("agent task", owner_id="owner-1")
        self.repository = SQLiteCheckpointRepository(self.database, b"k" * 32)
        self.store = AgentCheckpointStore(self.repository)

    def test_typed_checkpoint_round_trip(self):
        messages = (
            ModelMessage(MessageRole.USER, (TextPart("find status"),)),
            ModelMessage(
                MessageRole.ASSISTANT,
                (),
                tool_calls=(ToolCall("call-1", "lookup", {"query": "status"}),),
            ),
        )
        saved = self.store.save(
            self.task.task_id,
            owner_id="owner-1",
            model="offline-model",
            messages=messages,
            provider_state={"cursor": "opaque-state"},
            pending_tool_call_id="call-1",
        )
        reopened = AgentCheckpointStore(
            SQLiteCheckpointRepository(self.database, b"k" * 32)
        )
        loaded = reopened.load(self.task.task_id, owner_id="owner-1")
        self.assertEqual(saved.version, 1)
        self.assertEqual(loaded.messages, messages)
        self.assertEqual(loaded.model, "offline-model")
        self.assertEqual(loaded.provider_state, {"cursor": "opaque-state"})
        self.assertEqual(loaded.pending_tool_call_id, "call-1")

    def test_pending_call_must_exist_in_conversation(self):
        with self.assertRaisesRegex(ValueError, "must exist"):
            self.store.save(
                self.task.task_id,
                owner_id="owner-1",
                model="offline-model",
                messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
                pending_tool_call_id="missing-call",
            )

    def test_owner_scope_is_enforced(self):
        self.store.save(
            self.task.task_id,
            owner_id="owner-1",
            model="offline-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("hello"),)),),
        )
        self.assertIsNone(self.store.load(self.task.task_id, owner_id="owner-2"))
        self.assertFalse(self.store.delete(self.task.task_id, owner_id="owner-2"))

    def test_checkpoint_version_is_optimistic(self):
        first = self.store.save(
            self.task.task_id,
            owner_id="owner-1",
            model="offline-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("first"),)),),
        )
        second = self.store.save(
            self.task.task_id,
            owner_id="owner-1",
            model="offline-model",
            messages=(ModelMessage(MessageRole.USER, (TextPart("second"),)),),
            expected_version=first.version,
        )
        self.assertEqual(second.version, 2)

    def test_unknown_checkpoint_schema_is_rejected(self):
        self.repository.save(
            self.task.task_id,
            owner_id="owner-1",
            payload={"schema_version": 99},
        )
        with self.assertRaises(ConversationSerializationError):
            self.store.load(self.task.task_id, owner_id="owner-1")


if __name__ == "__main__":
    unittest.main()

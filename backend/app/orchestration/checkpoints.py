"""Typed checkpoint facade for resumable model conversations."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from backend.app.models.contracts import ModelMessage
from backend.app.orchestration.serialization import (
    ConversationSerializationError,
    deserialize_messages,
    serialize_messages,
)
from backend.app.persistence.sqlite_checkpoints import (
    CheckpointRecord,
    SQLiteCheckpointRepository,
)


@dataclass(frozen=True, slots=True)
class AgentCheckpoint:
    task_id: str
    version: int
    model: str
    messages: tuple[ModelMessage, ...]
    provider_state: Mapping[str, object] | None
    pending_tool_call_id: str | None
    updated_at: datetime


class AgentCheckpointStore:
    """Maps typed conversation state to authenticated encrypted SQLite records."""

    def __init__(self, repository: SQLiteCheckpointRepository) -> None:
        self._repository = repository

    def save(
        self,
        task_id: str,
        *,
        owner_id: str,
        model: str,
        messages: tuple[ModelMessage, ...],
        expected_version: int = 0,
        provider_state: Mapping[str, object] | None = None,
        pending_tool_call_id: str | None = None,
    ) -> AgentCheckpoint:
        if not model.strip():
            raise ValueError("model must not be empty")
        if provider_state is not None and not isinstance(provider_state, Mapping):
            raise ValueError("provider_state must be an object")
        known_call_ids = {
            call.call_id for message in messages for call in message.tool_calls
        }
        if pending_tool_call_id is not None and pending_tool_call_id not in known_call_ids:
            raise ValueError("pending tool call must exist in the checkpoint conversation")
        try:
            serialized_messages = serialize_messages(messages)
        except ConversationSerializationError:
            raise
        payload = {
            "schema_version": 1,
            "model": model,
            "messages": serialized_messages,
            "provider_state": dict(provider_state) if provider_state is not None else None,
            "pending_tool_call_id": pending_tool_call_id,
        }
        record = self._repository.save(
            task_id,
            owner_id=owner_id,
            payload=payload,
            expected_version=expected_version,
        )
        return self._to_checkpoint(record)

    def load(self, task_id: str, *, owner_id: str) -> AgentCheckpoint | None:
        record = self._repository.load(task_id, owner_id=owner_id)
        if record is None:
            return None
        return self._to_checkpoint(record)

    def delete(self, task_id: str, *, owner_id: str) -> bool:
        return self._repository.delete(task_id, owner_id=owner_id)

    @staticmethod
    def _to_checkpoint(record: CheckpointRecord) -> AgentCheckpoint:
        payload = record.payload
        if payload.get("schema_version") != 1:
            raise ConversationSerializationError("unsupported checkpoint schema version")
        model = payload.get("model")
        raw_messages = payload.get("messages")
        provider_state = payload.get("provider_state")
        pending_call_id = payload.get("pending_tool_call_id")
        if not isinstance(model, str) or not model.strip():
            raise ConversationSerializationError("checkpoint model is invalid")
        if provider_state is not None and not isinstance(provider_state, Mapping):
            raise ConversationSerializationError("checkpoint provider_state is invalid")
        if pending_call_id is not None and not isinstance(pending_call_id, str):
            raise ConversationSerializationError("checkpoint pending tool call ID is invalid")
        messages = deserialize_messages(raw_messages)
        known_call_ids = {
            call.call_id for message in messages for call in message.tool_calls
        }
        if pending_call_id is not None and pending_call_id not in known_call_ids:
            raise ConversationSerializationError("pending tool call is absent from conversation")
        return AgentCheckpoint(
            task_id=record.task_id,
            version=record.version,
            model=model,
            messages=messages,
            provider_state=dict(provider_state) if provider_state is not None else None,
            pending_tool_call_id=pending_call_id,
            updated_at=record.updated_at,
        )

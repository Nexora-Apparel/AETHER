"""Strict JSON serialization for encrypted agent conversation checkpoints."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from backend.app.models.contracts import (
    ImagePart,
    MessageRole,
    ModelMessage,
    ModelRequest,
    TextPart,
    ToolCall,
    validate_request_shape,
)


_MAX_MESSAGES = 500
_MAX_PARTS_PER_MESSAGE = 64
_MAX_TOOL_CALLS_PER_MESSAGE = 32


class ConversationSerializationError(ValueError):
    pass


def serialize_messages(messages: Sequence[ModelMessage]) -> list[dict[str, Any]]:
    if len(messages) > _MAX_MESSAGES:
        raise ConversationSerializationError("conversation exceeds the message limit")
    serialized: list[dict[str, Any]] = []
    for message in messages:
        parts: list[dict[str, Any]] = []
        for part in message.content:
            if isinstance(part, TextPart):
                parts.append({"type": "text", "text": part.text})
            elif isinstance(part, ImagePart):
                parts.append({
                    "type": "image",
                    "uri": part.uri,
                    "mime_type": part.mime_type,
                })
            else:
                raise ConversationSerializationError("unsupported content part")
        calls = [
            {
                "call_id": call.call_id,
                "name": call.name,
                "arguments": dict(call.arguments),
            }
            for call in message.tool_calls
        ]
        if len(parts) > _MAX_PARTS_PER_MESSAGE:
            raise ConversationSerializationError("message exceeds the content-part limit")
        if len(calls) > _MAX_TOOL_CALLS_PER_MESSAGE:
            raise ConversationSerializationError("message exceeds the tool-call limit")
        serialized.append({
            "role": message.role.value,
            "content": parts,
            "name": message.name,
            "tool_call_id": message.tool_call_id,
            "tool_calls": calls,
        })
    return serialized


def deserialize_messages(value: object) -> tuple[ModelMessage, ...]:
    if not isinstance(value, list) or len(value) > _MAX_MESSAGES:
        raise ConversationSerializationError("messages must be a bounded JSON array")
    messages: list[ModelMessage] = []
    try:
        for item in value:
            if not isinstance(item, Mapping):
                raise ConversationSerializationError("message must be a JSON object")
            if set(item) - {"role", "content", "name", "tool_call_id", "tool_calls"}:
                raise ConversationSerializationError("message contains unknown fields")
            role = MessageRole(item["role"])
            raw_parts = item.get("content", [])
            raw_calls = item.get("tool_calls", [])
            if not isinstance(raw_parts, list) or len(raw_parts) > _MAX_PARTS_PER_MESSAGE:
                raise ConversationSerializationError("invalid message content array")
            if not isinstance(raw_calls, list) or len(raw_calls) > _MAX_TOOL_CALLS_PER_MESSAGE:
                raise ConversationSerializationError("invalid tool-call array")
            parts = []
            for part in raw_parts:
                if not isinstance(part, Mapping):
                    raise ConversationSerializationError("content part must be an object")
                if part.get("type") == "text" and set(part) == {"type", "text"} and isinstance(part.get("text"), str):
                    parts.append(TextPart(part["text"]))
                elif part.get("type") == "image" and set(part) == {"type", "uri", "mime_type"} and isinstance(part.get("uri"), str):
                    mime_type = part.get("mime_type")
                    if mime_type is not None and not isinstance(mime_type, str):
                        raise ConversationSerializationError("image mime_type must be a string")
                    parts.append(ImagePart(part["uri"], mime_type))
                else:
                    raise ConversationSerializationError("unsupported or malformed content part")
            calls = []
            for call in raw_calls:
                if not isinstance(call, Mapping):
                    raise ConversationSerializationError("tool call must be an object")
                if set(call) != {"call_id", "name", "arguments"}:
                    raise ConversationSerializationError("tool call contains unknown or missing fields")
                call_id = call.get("call_id")
                tool_name = call.get("name")
                arguments = call.get("arguments")
                if not isinstance(call_id, str) or not isinstance(tool_name, str):
                    raise ConversationSerializationError("tool call ID and name must be strings")
                if not isinstance(arguments, Mapping):
                    raise ConversationSerializationError("tool call arguments must be an object")
                calls.append(ToolCall(
                    call_id=call_id,
                    name=tool_name,
                    arguments=dict(arguments),
                ))
            name = item.get("name")
            tool_call_id = item.get("tool_call_id")
            if name is not None and not isinstance(name, str):
                raise ConversationSerializationError("message name must be a string")
            if tool_call_id is not None and not isinstance(tool_call_id, str):
                raise ConversationSerializationError("tool_call_id must be a string")
            messages.append(ModelMessage(
                role=role,
                content=tuple(parts),
                name=name,
                tool_call_id=tool_call_id,
                tool_calls=tuple(calls),
            ))
        validate_request_shape(ModelRequest(
            model="checkpoint-validation",
            messages=tuple(messages),
        ))
    except ConversationSerializationError:
        raise
    except (KeyError, TypeError, ValueError):
        raise ConversationSerializationError("conversation checkpoint is malformed") from None
    return tuple(messages)

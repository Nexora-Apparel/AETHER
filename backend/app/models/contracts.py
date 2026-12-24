"""Provider-neutral contracts for AETHER model adapters.

This module intentionally uses only the Python standard library. Provider-specific
continuation state belongs in provider_state and must not be interpreted by core.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Mapping, Protocol


JsonObject = Mapping[str, Any]


class MessageRole(StrEnum):
    SYSTEM = "system"
    DEVELOPER = "developer"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class FinishReason(StrEnum):
    STOP = "stop"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    UNKNOWN = "unknown"


class ProviderErrorKind(StrEnum):
    AUTHENTICATION = "authentication"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INVALID_REQUEST = "invalid_request"
    CONTEXT_LENGTH = "context_length"
    POLICY = "policy"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str


@dataclass(frozen=True, slots=True)
class ImagePart:
    """A reference to an image; raw private file bytes should not enter logs."""

    uri: str
    mime_type: str | None = None


ContentPart = TextPart | ImagePart


@dataclass(frozen=True, slots=True)
class ModelMessage:
    role: MessageRole
    content: tuple[ContentPart, ...]
    name: str | None = None
    tool_call_id: str | None = None


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    description: str
    input_schema: JsonObject


@dataclass(frozen=True, slots=True)
class ToolCall:
    call_id: str
    name: str
    arguments: JsonObject


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    text: bool = True
    vision: bool = False
    audio: bool = False
    tool_calling: bool = False
    structured_output: bool = False
    reasoning_effort_levels: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModelRequest:
    model: str
    messages: tuple[ModelMessage, ...]
    tools: tuple[ToolDefinition, ...] = ()
    temperature: float | None = None
    max_output_tokens: int | None = None
    reasoning_effort: str | None = None
    response_format: JsonObject | None = None
    # Provider-specific continuation data is opaque to AETHER Core.
    provider_state: JsonObject | None = None
    metadata: JsonObject = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None


@dataclass(frozen=True, slots=True)
class ModelResponse:
    provider: str
    model: str
    response_id: str | None
    message: ModelMessage | None
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: FinishReason = FinishReason.UNKNOWN
    usage: TokenUsage = field(default_factory=TokenUsage)
    # Preserve required vendor continuation blocks/signatures without parsing them.
    provider_state: JsonObject | None = None
    warnings: tuple[str, ...] = ()


class ModelProviderError(Exception):
    """Normalized provider error; never include API keys or raw secret headers."""

    def __init__(
        self,
        kind: ProviderErrorKind,
        message: str,
        *,
        retryable: bool = False,
        retry_after_seconds: float | None = None,
        provider_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.retryable = retryable
        self.retry_after_seconds = retry_after_seconds
        self.provider_code = provider_code


class ModelProvider(Protocol):
    """Adapter interface implemented by OpenAI, Claude, Gemini, and others."""

    provider_name: str

    async def health_check(self) -> bool:
        """Return whether the configured provider is reachable and usable."""
        ...

    async def generate(self, request: ModelRequest) -> ModelResponse:
        """Generate a response or raise a normalized ModelProviderError."""
        ...


def validate_request_shape(request: ModelRequest) -> None:
    """Perform provider-independent validation before network dispatch."""
    if not request.model.strip():
        raise ValueError("model must be a non-empty identifier")
    if not request.messages:
        raise ValueError("at least one message is required")
    if request.max_output_tokens is not None and request.max_output_tokens <= 0:
        raise ValueError("max_output_tokens must be positive")
    if request.temperature is not None and not 0 <= request.temperature <= 2:
        raise ValueError("temperature must be between 0 and 2")
    names = [tool.name for tool in request.tools]
    if len(names) != len(set(names)):
        raise ValueError("tool names must be unique")
    for tool in request.tools:
        if not tool.name.strip():
            raise ValueError("tool name must be non-empty")
        if not isinstance(tool.input_schema, Mapping):
            raise ValueError(f"tool {tool.name!r} input_schema must be an object")

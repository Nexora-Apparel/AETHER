"""Deterministic model provider for tests and offline development."""
from __future__ import annotations

from .contracts import (
    FinishReason,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    MessageRole,
    TextPart,
    TokenUsage,
    validate_request_shape,
)


class MockModelProvider:
    provider_name = "mock"

    def __init__(self, response_text: str = "AETHER mock response") -> None:
        self.response_text = response_text
        self.requests: list[ModelRequest] = []

    async def health_check(self) -> bool:
        return True

    async def generate(self, request: ModelRequest) -> ModelResponse:
        validate_request_shape(request)
        self.requests.append(request)
        return ModelResponse(
            provider=self.provider_name,
            model=request.model,
            response_id=f"mock-{len(self.requests)}",
            message=ModelMessage(
                role=MessageRole.ASSISTANT,
                content=(TextPart(self.response_text),),
            ),
            finish_reason=FinishReason.STOP,
            usage=TokenUsage(input_tokens=0, output_tokens=0),
        )

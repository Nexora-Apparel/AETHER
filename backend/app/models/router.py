"""Fail-closed model routing for operator-verified free inference quotas."""
from __future__ import annotations

from typing import Mapping

from .contracts import (
    ImagePart,
    ModelProvider,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    ProviderErrorKind,
)
from .registry import DataClass, ModelRegistry, RoutingPolicy


class ModelRouter:
    """Select one explicitly registered free model; never fall back to paid APIs.

    The request's model identifier is an explicit routing constraint. Provider
    continuation state therefore stays pinned to that model/provider path.
    Quota is reserved before dispatch because a network failure may occur after
    the provider has accepted and billed/consumed a request.
    """

    provider_name = "aether_router"

    def __init__(
        self,
        registry: ModelRegistry,
        providers: Mapping[tuple[str, str], ModelProvider],
        *,
        policy: RoutingPolicy | None = None,
    ) -> None:
        self._registry = registry
        self._providers = {
            (provider.casefold(), model_id.casefold()): adapter
            for (provider, model_id), adapter in providers.items()
        }
        self._policy = policy or RoutingPolicy()

    async def health_check(self) -> bool:
        """Check local configuration only; never make a network/billable probe."""
        return any(
            self._providers.get((record.provider.casefold(), record.model_id.casefold()))
            is not None
            for record in self._registry.eligible(self._policy)
        )

    async def generate(self, request: ModelRequest) -> ModelResponse:
        image_required = any(
            isinstance(part, ImagePart)
            for message in request.messages
            for part in message.content
        )
        candidates = self._registry.eligible(
            self._policy,
            required_data_class=DataClass.PUBLIC,
            required_context_tokens=1,
            require_tool_calling=bool(request.tools),
            require_vision=image_required,
        )
        # The caller-selected model ID is deliberately pinned across turns.
        candidates = tuple(
            record for record in candidates
            if record.model_id.casefold() == request.model.casefold()
        )
        for record in candidates:
            adapter = self._providers.get(
                (record.provider.casefold(), record.model_id.casefold())
            )
            if adapter is None:
                continue
            reserved = self._registry.consume_free_request(
                record.provider, record.model_id
            )
            if reserved is None:
                continue
            # No automatic provider/model fallback: continuation state, privacy,
            # and quota semantics must remain explicit and auditable.
            return await adapter.generate(request)

        raise ModelProviderError(
            ProviderErrorKind.UNAVAILABLE,
            "no configured model matches the request with verified remaining free quota",
            retryable=False,
        )

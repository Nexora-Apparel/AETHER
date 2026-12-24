"""Fail-closed model routing for operator-verified free inference quotas."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from collections.abc import Awaitable, Callable
from typing import Mapping

from .contracts import (
    ImagePart,
    ModelProvider,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    ProviderErrorKind,
    TextPart,
    validate_request_shape,
)
from .registry import DataClass, ModelRecord, ModelRegistry, RoutingPolicy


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
        quota_sources: Mapping[str, Callable[[], Awaitable[int]]] | None = None,
    ) -> None:
        self._registry = registry
        self._providers = {
            (provider.casefold(), model_id.casefold()): adapter
            for (provider, model_id), adapter in providers.items()
        }
        self._provider_by_model: dict[str, str] = {}
        for provider, model_id in self._providers:
            existing = self._provider_by_model.get(model_id)
            if existing is not None and existing != provider:
                raise ValueError(
                    "each model ID must be pinned to exactly one provider adapter"
                )
            self._provider_by_model[model_id] = provider
        self._policy = policy or RoutingPolicy()
        self._quota_sources = {
            provider.casefold(): source
            for provider, source in (quota_sources or {}).items()
        }
        self._quota_lock = asyncio.Lock()

    async def health_check(self) -> bool:
        """Check local configuration only; never make a network/billable probe."""
        return any(
            self._providers.get((record.provider.casefold(), record.model_id.casefold()))
            is not None
            for record in self._registry.eligible(self._policy)
        )

    async def _dispatch(
        self, record: ModelRecord, adapter: ModelProvider, request: ModelRequest
    ) -> ModelResponse:
        # No automatic provider/model fallback: continuation state, privacy,
        # and quota semantics must remain explicit and auditable.
        routed_request = replace(request, model=record.model_id)
        response = await adapter.generate(routed_request)
        if response.model.casefold() != record.model_id.casefold():
            raise ModelProviderError(
                ProviderErrorKind.UNKNOWN,
                "provider returned a model ID different from the selected model",
            )
        return response

    async def generate(self, request: ModelRequest) -> ModelResponse:
        validate_request_shape(request)
        image_required = any(
            isinstance(part, ImagePart)
            for message in request.messages
            for part in message.content
        )
        prompt_chars = sum(
            len(part.text) if isinstance(part, TextPart) else 2048
            for message in request.messages
            for part in message.content
        )
        prompt_chars += sum(
            len(tool.name) + len(tool.description)
            + len(json.dumps(dict(tool.input_schema), separators=(",", ":")))
            for tool in request.tools
        )
        # Conservative rough estimate; unknown context windows fail closed.
        required_context = max(
            1, (prompt_chars + 1) // 2 + (request.max_output_tokens or 0)
        )
        candidates = self._registry.eligible(
            self._policy,
            required_data_class=DataClass(request.data_class),
            required_context_tokens=required_context,
            require_tool_calling=bool(request.tools),
            require_vision=image_required,
        )
        # The caller-selected model ID is deliberately pinned across turns.
        selected_model = request.model.casefold()
        selected_provider = self._provider_by_model.get(selected_model)
        candidates = tuple(
            record for record in candidates
            if record.model_id.casefold() == selected_model
            and record.provider.casefold() == selected_provider
        )
        for record in candidates:
            adapter = self._providers.get(
                (record.provider.casefold(), record.model_id.casefold())
            )
            if adapter is None:
                continue
            if record.quota_refresh_required:
                quota_source = self._quota_sources.get(record.provider.casefold())
                if quota_source is None:
                    continue
                # Keep refresh, local reservation, and dispatch serialized so a
                # stale quota snapshot cannot be reused by concurrent requests.
                async with self._quota_lock:
                    try:
                        live_remaining = await quota_source()
                        self._registry.refresh_free_quota(
                            record.provider, record.model_id, live_remaining
                        )
                    except Exception:
                        raise ModelProviderError(
                            ProviderErrorKind.UNAVAILABLE,
                            "live free-model quota could not be verified; dispatch blocked",
                            retryable=True,
                        ) from None
                    reserved = self._registry.reserve_request(
                        record.provider, record.model_id
                    )
                    if reserved is None:
                        continue
                    return await self._dispatch(record, adapter, request)

            reserved = self._registry.reserve_request(
                record.provider, record.model_id
            )
            if reserved is None:
                continue
            return await self._dispatch(record, adapter, request)

        raise ModelProviderError(
            ProviderErrorKind.UNAVAILABLE,
            "no configured model matches the request with verified remaining free quota",
            retryable=False,
        )

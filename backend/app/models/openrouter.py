"""OpenRouter free-model quota probe and zero-budget router factory.

Only explicitly pinned model IDs ending in ':free' are accepted. The quota
probe is read-only and fails closed when the provider's current daily quota
cannot be verified.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, Mapping, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .contracts import ModelCapabilities
from .openai_compatible import OpenAICompatibleChatProvider
from .registry import CostClass, DataClass, ModelRecord, ModelRegistry
from .router import ModelRouter


class OpenRouterQuotaError(RuntimeError):
    pass


class OpenRouterQuotaTransport(Protocol):
    async def get_json(
        self, url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> Mapping[str, Any]: ...


class UrllibOpenRouterQuotaTransport:
    async def get_json(
        self, url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> Mapping[str, Any]:
        return await asyncio.to_thread(
            self._get_json_sync, url, headers, timeout_seconds
        )

    @staticmethod
    def _get_json_sync(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> Mapping[str, Any]:
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise OpenRouterQuotaError(
                "OpenRouter quota endpoint could not be read"
            ) from None
        if not isinstance(payload, dict):
            raise OpenRouterQuotaError("OpenRouter quota response is malformed")
        return payload


class OpenRouterFreeQuotaClient:
    """Read the authenticated key's provider-reported free-model daily quota."""

    endpoint = "https://openrouter.ai/api/v1/key"

    def __init__(
        self,
        api_key: str,
        *,
        transport: OpenRouterQuotaTransport | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("OpenRouter API key must not be empty")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._api_key = api_key
        self._transport = transport or UrllibOpenRouterQuotaTransport()
        self._timeout_seconds = timeout_seconds

    async def remaining_free_requests(self) -> int:
        try:
            payload = await self._transport.get_json(
                self.endpoint,
                {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"},
                self._timeout_seconds,
            )
            data = payload.get("data")
            quota = data.get("free_model_daily_requests") if isinstance(data, dict) else None
            remaining = quota.get("remaining") if isinstance(quota, dict) else None
            if isinstance(remaining, bool) or not isinstance(remaining, int) or remaining < 0:
                raise ValueError("invalid remaining quota")
            return remaining
        except Exception:
            # Never expose provider payloads, transport details, or credentials.
            raise OpenRouterQuotaError(
                "OpenRouter free-model quota could not be verified"
            ) from None


def build_openrouter_free_router(
    api_key: str,
    *,
    model_id: str = "nvidia/nemotron-3.5-super-vl:free",
    timeout_seconds: float = 45.0,
) -> ModelRouter:
    """Build a public-data-only OpenRouter route with live quota checks.

    This function does not make network requests at construction time. The
    provider key is held in memory only; callers should load it from a secret
    environment variable and never persist it in task records or source code.
    """
    if not model_id.endswith(":free"):
        raise ValueError("zero-budget OpenRouter model IDs must end in ':free'")
    quota_client = OpenRouterFreeQuotaClient(api_key)
    provider = OpenAICompatibleChatProvider(
        base_url="https://openrouter.ai/api/v1",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        accepted_data_classes=frozenset({"public"}),
    )
    record = ModelRecord(
        provider="openrouter",
        model_id=model_id,
        capabilities=ModelCapabilities(
            text=True, vision=True, tool_calling=True, structured_output=True
        ),
        cost_class=CostClass.FREE,
        free_tier_verified=True,
        remaining_free_requests=None,
        context_window_tokens=1_000_000,
        max_output_tokens=131_072,
        accepted_data_classes=frozenset({DataClass.PUBLIC}),
        quota_refresh_required=True,
        notes="Pinned OpenRouter free variant; public data only; live daily quota probe required.",
    )
    registry = ModelRegistry([record])
    return ModelRouter(
        registry,
        {("openrouter", model_id): provider},
        quota_sources={"openrouter": quota_client.remaining_free_requests},
    )

"""OpenRouter free-model quota probe and zero-budget router factory.

Only pinned :free model variants are accepted. The factory configures the
operator-requested coding/reasoning models and keeps all remote data public-only.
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
from backend.app.persistence.sqlite_quota import SQLiteQuotaLedger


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
        return await asyncio.to_thread(self._get_json_sync, url, headers, timeout_seconds)

    @staticmethod
    def _get_json_sync(
        url: str, headers: Mapping[str, str], timeout_seconds: float
    ) -> Mapping[str, Any]:
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError):
            raise OpenRouterQuotaError("OpenRouter quota endpoint could not be read") from None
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
            raise OpenRouterQuotaError(
                "OpenRouter free-model quota could not be verified"
            ) from None


OPENROUTER_REQUESTED_FREE_MODELS = (
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "particle-ai/particle-1:free",
)


def build_openrouter_free_router(
    api_key: str,
    *,
    model_id: str = "z-ai/glm-5.3:free",
    fallback_model_ids: tuple[str, ...] = (
        "nvidia/nemotron-3-ultra-550b-a55b:free",
        "particle-ai/particle-1:free",
    ),
    timeout_seconds: float = 45.0,
    quota_ledger: SQLiteQuotaLedger | None = None,
) -> ModelRouter:
    """Build a public-data-only router with bounded model failover.

    This does not perform a request during construction. Load api_key from a
    secret environment variable; never persist it in task records or source.
    Model requests must set allow_free_fallback=True to enable failover.
    """
    model_ids = tuple(dict.fromkeys((model_id, *fallback_model_ids)))
    if not model_ids or any(not item.endswith(":free") for item in model_ids):
        raise ValueError("OpenRouter model IDs must end in ':free'; every model must be an explicitly free variant")
    quota_client = OpenRouterFreeQuotaClient(api_key)
    provider = OpenAICompatibleChatProvider(
        base_url="https://openrouter.ai/api/v1",
        api_key=api_key,
        timeout_seconds=timeout_seconds,
        accepted_data_classes=frozenset({"public"}),
    )
    records = [
        ModelRecord(
            provider="openrouter",
            model_id=identifier,
            capabilities=ModelCapabilities(
                text=True, vision=False, tool_calling=True, structured_output=False
            ),
            cost_class=CostClass.FREE,
            free_tier_verified=True,
            remaining_free_requests=None,
            context_window_tokens=1_000_000,
            accepted_data_classes=frozenset({DataClass.PUBLIC}),
            quota_refresh_required=True,
            quota_bucket="free_model_daily_requests",
            notes="Pinned OpenRouter :free variant; public data only; live shared daily quota probe required.",
        )
        for identifier in model_ids
    ]
    registry = ModelRegistry(records)
    providers = {("openrouter", identifier): provider for identifier in model_ids}
    return ModelRouter(
        registry,
        providers,
        quota_sources={"openrouter": quota_client.remaining_free_requests},
        max_fallbacks=len(model_ids) - 1,
        quota_ledger=quota_ledger,
    )

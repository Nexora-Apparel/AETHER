"""Cloudflare live-chat provider routing and conservative D1 quotas.

OpenRouter is interactive-only. Cron never imports or calls this module.
Every :free generation attempt reserves one UTC-day slot before the request.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

try:
    from .d1 import D1Database
except ImportError:
    from d1 import D1Database


OPENROUTER_MODELS = (
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "particle-ai/particle-1:free",
)
OPENROUTER_DAILY_CAP = 48
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"


def _native(value: Any) -> Any:
    try:
        from pyodide.ffi import to_py
        return to_py(value)
    except (ImportError, TypeError, ValueError):
        return value


def _changes(result: Any) -> int:
    native = _native(result)
    if isinstance(native, dict):
        return int((native.get("meta") or {}).get("changes", 0))
    meta = getattr(native, "meta", None)
    if meta is not None:
        meta = _native(meta)
        return int(meta.get("changes", 0))
    return 0


class D1OpenRouterQuotaLedger:
    """Global, atomic daily cap shared by all authenticated interactive chats."""

    def __init__(self, database: D1Database) -> None:
        self._db = database

    async def reserve_request(self, *, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None or current.utcoffset() is None:
            raise ValueError("now must be timezone-aware")
        utc_now = current.astimezone(timezone.utc)
        day = utc_now.date().isoformat()
        results = await self._db.batch([
            ("""INSERT INTO openrouter_daily_budget
                (budget_day, requests_reserved, updated_at)
                VALUES (?, 1, ?)
                ON CONFLICT(budget_day) DO UPDATE SET
                  requests_reserved = openrouter_daily_budget.requests_reserved + 1,
                  updated_at = excluded.updated_at
                WHERE openrouter_daily_budget.requests_reserved < ?""",
             (day, utc_now.isoformat(), OPENROUTER_DAILY_CAP)),
        ])
        return bool(results and _changes(results[0]) == 1)


@dataclass(frozen=True, slots=True)
class ProviderResult:
    payload: dict[str, Any]
    model: str
    provider: str


class FetchTransport:
    """Use the Workers runtime fetch API; no extra package or outbound proxy."""

    async def post_json(
        self, url: str, headers: dict[str, str], body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        from js import Object, fetch  # Available in the Cloudflare Python Workers runtime.
        from pyodide.ffi import to_js
        options = to_js({
            "method": "POST",
            "headers": headers,
            "body": json.dumps(body, ensure_ascii=False),
        }, dict_converter=Object.fromEntries)
        response = await fetch(url, options)
        raw = await response.text()
        try:
            payload = json.loads(raw)
        except (TypeError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return int(response.status), _native(payload)


class OpenRouterLiveProvider:
    """Try pinned free models in order, then return control for CF fallback."""

    def __init__(
        self, api_key: str, ledger: D1OpenRouterQuotaLedger,
        *, transport: Any | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("OpenRouter key is required")
        self._key = api_key.strip()
        self._ledger = ledger
        self._transport = transport or FetchTransport()

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
    ) -> ProviderResult | None:
        for model in OPENROUTER_MODELS:
            try:
                if not await self._ledger.reserve_request():
                    return None
                body: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "stream": False,
                }
                if tools:
                    body["tools"] = tools
                    body["tool_choice"] = "auto"
                    body["parallel_tool_calls"] = False
                status, payload = await self._transport.post_json(
                    OPENROUTER_ENDPOINT,
                    {
                        "Authorization": f"Bearer {self._key}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "HTTP-Referer": "https://workers.dev",
                        "X-Title": "AETHER",
                    },
                    body,
                )
            except Exception:
                # Reservation is intentionally not refunded: the provider may
                # have received the request before the transport failed.
                continue
            if status == 429 or status in (401, 402):
                # A rate-limit, invalid-key or billing response is an immediate
                # signal to use the independent Cloudflare path.
                return None
            if status >= 500:
                continue
            if status < 200 or status >= 300:
                continue
            choices = payload.get("choices")
            if isinstance(choices, list) and choices:
                return ProviderResult(payload=payload, model=model, provider="openrouter")
        return None


class PollinationsLiveProvider:
    """Optional user-authorized fallback; requires a secret key and provider budget."""

    endpoint = "https://gen.pollinations.ai/v1/chat/completions"

    def __init__(self, api_key: str, *, transport: Any | None = None) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Pollinations secret key is required")
        self._key = api_key.strip()
        self._transport = transport or FetchTransport()

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
    ) -> ProviderResult | None:
        body: dict[str, Any] = {
            "model": "openai",
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False
        try:
            status, payload = await self._transport.post_json(
                self.endpoint,
                {
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "HTTP-Referer": "https://workers.dev",
                    "X-Title": "AETHER",
                },
                body,
            )
        except Exception:
            return None
        choices = payload.get("choices")
        if status < 200 or status >= 300 or not isinstance(choices, list) or not choices:
            return None
        return ProviderResult(payload=payload, model=str(payload.get("model") or "openai"), provider="pollinations")

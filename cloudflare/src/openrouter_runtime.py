"""Cloudflare live-chat provider routing and conservative D1 quotas.

OpenRouter is interactive-only. Cron never imports or calls this module.
Every :free generation attempt reserves one UTC-day slot before the request.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

try:
    from .d1 import D1Database
except ImportError:
    from d1 import D1Database


OPENROUTER_MODELS = (
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
)
OPENROUTER_DAILY_CAP = 48
OPENROUTER_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"

# Diagnostics are deliberately allowlisted. Never log prompts, headers, keys,
# provider response bodies, exception strings, or account identifiers.
def emit_provider_diagnostic(provider: str, stage: str, code: str) -> None:
    allowed_providers = {"openrouter", "cloudflare", "pollinations", "kilo", "nvidia", "groq"}
    allowed_stages = {"quota", "transport", "response", "inference", "configuration"}
    allowed_codes = {
        "quota_database_error", "daily_cap_exhausted", "network_error",
        "http_401", "http_402", "http_403", "http_429", "http_4xx", "http_5xx",
        "invalid_response", "empty_choices", "runtime_error", "not_configured",
        "timeout", "capacity", "binding_error",
    }
    if provider not in allowed_providers or stage not in allowed_stages or code not in allowed_codes:
        return
    print("AETHER_PROVIDER_DIAGNOSTIC " + json.dumps({
        "provider": provider, "stage": stage, "code": code,
    }, separators=(",", ":")))


def is_usable_chat_completion(payload: Any) -> bool:
    """Validate the first assistant choice before accepting a provider's 2xx response.

    A tool-call response is usable only when the first call is structurally valid
    and its arguments decode to a JSON object, matching the single-call executor.
    """
    if not isinstance(payload, dict):
        return False
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return False
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        message = choice.get("message")
        if not isinstance(message, dict):
            continue
        tool_calls = message.get("tool_calls")
        if tool_calls is not None:
            if not isinstance(tool_calls, list) or not tool_calls:
                continue
            call = tool_calls[0]
            if not isinstance(call, dict) or not isinstance(call.get("id"), str) or not call["id"].strip():
                continue
            function = call.get("function")
            if not isinstance(function, dict) or not isinstance(function.get("name"), str) or not function["name"].strip():
                continue
            arguments = function.get("arguments", "{}")
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments or "{}")
                except (TypeError, ValueError):
                    continue
            if not isinstance(arguments, dict):
                continue
            return True
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return True
    return False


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

    async def get_bytes(self, url: str, headers: dict[str, str]) -> tuple[int, bytes, str]:
        from js import Object, Uint8Array, fetch
        from pyodide.ffi import to_js
        options = to_js({"method": "GET", "headers": headers}, dict_converter=Object.fromEntries)
        response = await fetch(url, options)
        buffer = await response.arrayBuffer()
        raw = _native(Uint8Array.new(buffer))
        return int(response.status), bytes(raw), str(response.headers.get("content-type") or "image/jpeg")


class OpenRouterLiveProvider:
    """Try pinned free models in order, then return control for CF fallback."""

    def __init__(
        self, api_key: str, ledger: D1OpenRouterQuotaLedger,
        *, transport: Any | None = None, diagnostic: Any | None = None,
    ) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("OpenRouter key is required")
        self._key = api_key.strip()
        self._ledger = ledger
        self._transport = transport or FetchTransport()
        self._diagnostic = diagnostic or emit_provider_diagnostic

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
        models: tuple[str, ...] | None = None,
    ) -> ProviderResult | None:
        for model in (models or OPENROUTER_MODELS):
            try:
                reserved = await self._ledger.reserve_request()
            except Exception:
                self._diagnostic("openrouter", "quota", "quota_database_error")
                return None
            if not reserved:
                self._diagnostic("openrouter", "quota", "daily_cap_exhausted")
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
            try:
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
                # Do not refund: the provider may have received the request.
                self._diagnostic("openrouter", "transport", "network_error")
                continue

            if status == 429:
                self._diagnostic("openrouter", "response", "http_429")
                return None
            if status == 401:
                self._diagnostic("openrouter", "response", "http_401")
                return None
            if status == 402:
                self._diagnostic("openrouter", "response", "http_402")
                return None
            if status >= 500:
                self._diagnostic("openrouter", "response", "http_5xx")
                continue
            if status < 200 or status >= 300:
                self._diagnostic("openrouter", "response", "http_4xx")
                continue
            if is_usable_chat_completion(payload):
                return ProviderResult(payload=payload, model=model, provider="openrouter")
            self._diagnostic("openrouter", "response", "invalid_response")
        return None


class KiloAnonymousFreeProvider:
    """Kilo's anonymous free-model router with one bounded transient retry."""

    endpoint = "https://ai-gateway.kilo.ai/api/v1/chat/completions"
    model = "kilo-auto/free"
    max_attempts = 2
    retry_delay_seconds = 0.25

    def __init__(self, *, transport: Any | None = None, diagnostic: Any | None = None) -> None:
        self._transport = transport or FetchTransport()
        self._diagnostic = diagnostic or emit_provider_diagnostic
        self.last_failure_reason = "not_attempted"

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
    ) -> ProviderResult | None:
        self.last_failure_reason = "unavailable"
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False

        for attempt in range(self.max_attempts):
            try:
                # Anonymous requests intentionally contain no Authorization header.
                status, payload = await self._transport.post_json(
                    self.endpoint,
                    {"Content-Type": "application/json", "Accept": "application/json"},
                    body,
                )
            except Exception:
                self.last_failure_reason = "network_error"
                self._diagnostic("kilo", "transport", self.last_failure_reason)
                if attempt + 1 < self.max_attempts:
                    await asyncio.sleep(self.retry_delay_seconds)
                    continue
                return None

            if status == 429:
                # Do not retry rate limits: another immediate request increases
                # pressure on the same anonymous quota and delays other providers.
                self.last_failure_reason = "rate_limited"
                self._diagnostic("kilo", "response", "http_429")
                return None
            if status >= 500:
                self.last_failure_reason = "temporarily_unavailable"
                self._diagnostic("kilo", "response", "http_5xx")
                if attempt + 1 < self.max_attempts:
                    await asyncio.sleep(self.retry_delay_seconds)
                    continue
                return None
            if status < 200 or status >= 300:
                self.last_failure_reason = "request_rejected"
                self._diagnostic("kilo", "response", "http_4xx")
                return None
            if not is_usable_chat_completion(payload):
                self.last_failure_reason = "empty_response"
                self._diagnostic("kilo", "response", "invalid_response")
                if attempt + 1 < self.max_attempts:
                    await asyncio.sleep(self.retry_delay_seconds)
                    continue
                return None

            self.last_failure_reason = ""
            return ProviderResult(
                payload=payload,
                model=str(payload.get("model") or self.model),
                provider="kilo",
            )
        return None


class NVIDIANIMProvider:
    """NVIDIA NIM trial provider; uses only explicitly approved model IDs."""
    endpoint = "https://integrate.api.nvidia.com/v1/chat/completions"
    models = ("nvidia/nemotron-3.5-super-vl-120b-a12b", "moonshotai/kimi-k3.1-pro")

    def __init__(self, api_key: str, *, transport: Any | None = None, diagnostic: Any | None = None) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("NVIDIA API key is required")
        self._key = api_key.strip()
        self._transport = transport or FetchTransport()
        self._diagnostic = diagnostic or emit_provider_diagnostic

    async def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, max_tokens: int = 1024, temperature: float = 0.6) -> ProviderResult | None:
        for model in self.models:
            body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": temperature, "stream": False}
            if tools:
                body.update({"tools": tools, "tool_choice": "auto", "parallel_tool_calls": False})
            try:
                status, payload = await self._transport.post_json(
                    self.endpoint,
                    {"Authorization": f"Bearer {self._key}", "Content-Type": "application/json", "Accept": "application/json"},
                    body,
                )
            except Exception:
                self._diagnostic("nvidia", "transport", "network_error")
                continue
            if status == 429:
                self._diagnostic("nvidia", "response", "http_429")
                return None
            if status >= 500:
                self._diagnostic("nvidia", "response", "http_5xx")
                continue
            if status in {401, 402, 403}:
                self._diagnostic("nvidia", "response", f"http_{status}")
                return None
            if status < 200 or status >= 300:
                self._diagnostic("nvidia", "response", "http_4xx")
                continue
            if is_usable_chat_completion(payload):
                return ProviderResult(payload=payload, model=str(payload.get("model") or model), provider="nvidia")
            self._diagnostic("nvidia", "response", "invalid_response")
        return None


class GroqLiveProvider:
    """Single-model Groq route; never substitutes another model or retries quota failures."""

    endpoint = "https://api.groq.com/openai/v1/chat/completions"
    model = "openai/gpt-oss-120b"

    def __init__(self, api_key: str, *, transport: Any | None = None, diagnostic: Any | None = None) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Groq API key is required")
        self._key = api_key.strip()
        self._transport = transport or FetchTransport()
        self._diagnostic = diagnostic or emit_provider_diagnostic

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
    ) -> ProviderResult | None:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_completion_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            body.update({
                "tools": tools,
                "tool_choice": "auto",
                "parallel_tool_calls": False,
            })
        try:
            status, payload = await self._transport.post_json(
                self.endpoint,
                {
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                body,
            )
        except Exception:
            self._diagnostic("groq", "transport", "network_error")
            return None

        if status == 429:
            self._diagnostic("groq", "response", "http_429")
            return None
        if status == 401:
            self._diagnostic("groq", "response", "http_401")
            return None
        if status == 402:
            self._diagnostic("groq", "response", "http_402")
            return None
        if status == 403:
            self._diagnostic("groq", "response", "http_403")
            return None
        if status >= 500:
            self._diagnostic("groq", "response", "http_5xx")
            return None
        if status < 200 or status >= 300:
            self._diagnostic("groq", "response", "http_4xx")
            return None

        if not is_usable_chat_completion(payload):
            self._diagnostic("groq", "response", "invalid_response")
            return None

        return ProviderResult(
            payload=payload,
            model=str(payload.get("model") or self.model),
            provider="groq",
        )


class PollinationsLiveProvider:
    """Use the secret-key API when configured; otherwise try the legacy anonymous route."""

    authenticated_endpoint = "https://gen.pollinations.ai/v1/chat/completions"
    # Legacy public text route is retained only as a best-effort, keyless fallback.
    anonymous_endpoint = "https://text.pollinations.ai/openai"

    def __init__(self, api_key: str | None = None, *, model: str = "openai",
                 transport: Any | None = None) -> None:
        self._key = api_key.strip() if isinstance(api_key, str) else ""
        if model not in {"openai", "qwen-coder"}:
            raise ValueError("Pollinations model is not allowlisted")
        self._model = model
        self._transport = transport or FetchTransport()

    async def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
        *, max_tokens: int = 1024, temperature: float = 0.6,
    ) -> ProviderResult | None:
        body: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
            body["parallel_tool_calls"] = False
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
            headers["HTTP-Referer"] = "https://workers.dev"
            headers["X-Title"] = "AETHER"
        endpoint = self.authenticated_endpoint if self._key else self.anonymous_endpoint
        try:
            status, payload = await self._transport.post_json(endpoint, headers, body)
        except Exception:
            return None
        if status < 200 or status >= 300 or not is_usable_chat_completion(payload):
            return None
        provider = "pollinations" if self._key else "pollinations-anonymous"
        return ProviderResult(payload=payload, model=str(payload.get("model") or self._model), provider=provider)


class PollinationsImageProvider:
    """Server-side authenticated image generation; API credentials never reach the browser."""

    endpoint = "https://gen.pollinations.ai/image/"

    def __init__(self, api_key: str, *, transport: Any | None = None, diagnostic: Any | None = None) -> None:
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("Pollinations secret key is required")
        self._key = api_key.strip()
        self._transport = transport or FetchTransport()
        self._diagnostic = diagnostic or emit_provider_diagnostic

    async def generate(self, prompt: str, *, width: int = 1024, height: int = 1024) -> tuple[bytes, str] | None:
        from urllib.parse import quote
        url = self.endpoint + quote(str(prompt).strip(), safe="") + f"?width={width}&height={height}&model=flux&nologo=true"
        try:
            status, content, content_type = await self._transport.get_bytes(
                url, {"Authorization": f"Bearer {self._key}", "Accept": "image/*"}
            )
        except Exception:
            self._diagnostic("pollinations", "transport", "network_error")
            return None
        if status < 200 or status >= 300:
            self._diagnostic("pollinations", "response", "http_5xx" if status >= 500 else "http_4xx")
            return None
        if not content or not content_type.lower().startswith("image/"):
            self._diagnostic("pollinations", "response", "invalid_response")
            return None
        return content, content_type.split(";", 1)[0]

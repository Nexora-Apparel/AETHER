"""OpenAI-compatible Chat Completions adapter using only the standard library.

Use this adapter only for endpoints that document compatibility with the
/chat/completions contract. It is not a universal adapter for every provider API.
"""
from __future__ import annotations

import asyncio
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from typing import Any, Mapping, Protocol
from urllib.parse import urlparse

from .contracts import (
    FinishReason,
    ImagePart,
    MessageRole,
    ModelMessage,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    ProviderErrorKind,
    TextPart,
    TokenUsage,
    ToolCall,
    validate_request_shape,
)


class JsonTransport(Protocol):
    async def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout_seconds: float,
    ) -> Mapping[str, Any]: ...


class UrllibJsonTransport:
    """Small async wrapper around urllib; no third-party runtime dependency."""

    async def post_json(
        self,
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        return await asyncio.to_thread(
            self._post_json_sync, url, headers, payload, timeout_seconds
        )

    @staticmethod
    def _post_json_sync(
        url: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        request = Request(url, data=body, headers=dict(headers), method="POST")
        try:
            with urlopen(request, timeout=timeout_seconds) as response:
                parsed = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raw = exc.read(4096).decode("utf-8", errors="replace")
            kind = ProviderErrorKind.RATE_LIMIT if exc.code == 429 else (
                ProviderErrorKind.AUTHENTICATION if exc.code in (401, 403)
                else ProviderErrorKind.INVALID_REQUEST if 400 <= exc.code < 500
                else ProviderErrorKind.UNAVAILABLE
            )
            raise ModelProviderError(
                kind,
                f"provider returned HTTP {exc.code}",
                retryable=exc.code == 429 or exc.code >= 500,
                provider_code=str(exc.code),
            ) from None
        except (URLError, TimeoutError, OSError):
            raise ModelProviderError(
                ProviderErrorKind.UNAVAILABLE,
                "provider connection failed",
                retryable=True,
            ) from None
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ModelProviderError(
                ProviderErrorKind.UNKNOWN,
                "provider returned invalid JSON",
            ) from None
        if not isinstance(parsed, dict):
            raise ModelProviderError(ProviderErrorKind.UNKNOWN, "provider response must be an object")
        return parsed


class OpenAICompatibleChatProvider:
    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        transport: JsonTransport | None = None,
        timeout_seconds: float = 45.0,
        accepted_data_classes: frozenset[str] | None = None,
    ) -> None:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"https", "http"} or not parsed.netloc:
            raise ValueError("base_url must be an absolute HTTP(S) URL")
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("non-local provider endpoints must use HTTPS")
        is_local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if api_key is not None and not api_key.strip():
            raise ValueError("api_key must not be empty when supplied")
        if not is_local and not api_key:
            raise ValueError("remote provider endpoints require an API key")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self._endpoint = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._is_local = is_local
        accepted = accepted_data_classes
        if accepted is None:
            accepted = (
                frozenset({"public", "internal", "confidential"})
                if is_local else frozenset({"public"})
            )
        if not accepted or not accepted <= {"public", "internal", "confidential"}:
            raise ValueError("accepted_data_classes must contain supported non-secret classes")
        self._accepted_data_classes = frozenset(accepted)
        self._transport = transport or UrllibJsonTransport()
        self._timeout_seconds = timeout_seconds

    async def health_check(self) -> bool:
        # Avoid hidden network requests or billing just to check configuration.
        return bool(self._endpoint and (self._is_local or self._api_key))

    async def generate(self, request: ModelRequest) -> ModelResponse:
        validate_request_shape(request)
        if request.data_class not in self._accepted_data_classes:
            raise ModelProviderError(
                ProviderErrorKind.POLICY,
                "provider endpoint is not approved for this request data classification",
            )
        if request.provider_state is not None:
            raise ValueError("this adapter does not accept provider-specific continuation state")
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [self._serialize_message(message) for message in request.messages],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        if request.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": dict(tool.input_schema),
                    },
                }
                for tool in request.tools
            ]
        try:
            headers = {
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            if self._api_key is not None:
                headers["Authorization"] = f"Bearer {self._api_key}"
            raw = await self._transport.post_json(
                self._endpoint,
                headers,
                payload,
                self._timeout_seconds,
            )
        except ModelProviderError:
            raise
        except Exception:
            # Never forward arbitrary transport exceptions: they may contain headers.
            raise ModelProviderError(
                ProviderErrorKind.UNKNOWN,
                "provider transport failed",
                retryable=True,
            ) from None
        return self._parse_response(request.model, raw)

    @staticmethod
    def _serialize_message(message: ModelMessage) -> dict[str, Any]:
        if not message.content and message.tool_calls:
            content: Any = None
        elif all(isinstance(part, TextPart) for part in message.content):
            content = "".join(part.text for part in message.content if isinstance(part, TextPart))
        else:
            content = []
            for part in message.content:
                if isinstance(part, TextPart):
                    content.append({"type": "text", "text": part.text})
                elif isinstance(part, ImagePart):
                    if not part.uri.startswith(("https://", "http://", "data:")):
                        raise ValueError("image URI must be HTTPS, HTTP, or a data URI")
                    content.append({"type": "image_url", "image_url": {"url": part.uri}})
        result: dict[str, Any] = {"role": message.role.value, "content": content}
        if message.name:
            result["name"] = message.name
        if message.tool_call_id:
            result["tool_call_id"] = message.tool_call_id
        if message.tool_calls:
            result["tool_calls"] = [
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(dict(call.arguments), separators=(",", ":")),
                    },
                }
                for call in message.tool_calls
            ]
        return result

    def _parse_response(self, requested_model: str, raw: Mapping[str, Any]) -> ModelResponse:
        try:
            choices = raw["choices"]
            choice = choices[0]
            message_data = choice["message"]
            finish = choice.get("finish_reason")
            usage_data = raw.get("usage") or {}
            tool_calls = tuple(
                ToolCall(
                    call_id=str(item["id"]),
                    name=str(item["function"]["name"]),
                    arguments=self._parse_arguments(item["function"].get("arguments", "{}")),
                )
                for item in message_data.get("tool_calls", [])
            )
            content = message_data.get("content")
            message = None
            if content is not None:
                if isinstance(content, str):
                    parts = (TextPart(content),)
                elif isinstance(content, list):
                    parts = tuple(
                        TextPart(str(part.get("text", "")))
                        for part in content if isinstance(part, dict) and part.get("type") == "text"
                    )
                else:
                    raise ValueError("unsupported assistant content")
                message = ModelMessage(MessageRole.ASSISTANT, parts)
            finish_reason = {
                "stop": FinishReason.STOP,
                "length": FinishReason.LENGTH,
                "tool_calls": FinishReason.TOOL_CALLS,
                "function_call": FinishReason.TOOL_CALLS,
                "content_filter": FinishReason.CONTENT_FILTER,
            }.get(finish, FinishReason.UNKNOWN)
            return ModelResponse(
                provider=self.provider_name,
                model=str(raw.get("model") or requested_model),
                response_id=str(raw["id"]) if raw.get("id") is not None else None,
                message=message,
                tool_calls=tool_calls,
                finish_reason=finish_reason,
                usage=TokenUsage(
                    input_tokens=usage_data.get("prompt_tokens"),
                    output_tokens=usage_data.get("completion_tokens"),
                ),
            )
        except (KeyError, IndexError, TypeError, ValueError):
            raise ModelProviderError(
                ProviderErrorKind.UNKNOWN,
                "provider response did not match the expected chat-completions shape",
            ) from None

    @staticmethod
    def _parse_arguments(value: Any) -> Mapping[str, Any]:
        if isinstance(value, dict):
            return value
        parsed = json.loads(value)
        if not isinstance(parsed, dict):
            raise ValueError("tool arguments must be a JSON object")
        return parsed

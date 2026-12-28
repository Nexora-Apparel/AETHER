"""Deterministic provider-mode routing policy for AETHER chat.""" 
from __future__ import annotations

import re
from typing import Literal

ProviderMode = Literal["auto", "cloudflare", "openrouter"]
CLOUDFLARE_CHAT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

_ENGINEERING_INTENT = re.compile(
    r"\b(code|coding|program|debug|debugging|stack trace|traceback|compile|"
    r"refactor|implement|architecture|architect|repository|repo|pull request|"
    r"deployment|deploy|api|database schema|migration|unit test|test suite|"
    r"function|script|typescript|javascript|python|sql|html|css|kotlin|"
    r"build an app|build a website|write code|fix this bug)\b",
    re.IGNORECASE,
)


def normalize_provider_mode(value: str | None) -> ProviderMode:
    if value in {"auto", "cloudflare", "openrouter"}:
        return value
    return "auto"


def should_use_openrouter(mode: ProviderMode, message: str) -> bool:
    if mode == "cloudflare":
        return False
    if mode == "openrouter":
        return True
    return bool(_ENGINEERING_INTENT.search(message or ""))


def cloudflare_model_for_mode(mode: ProviderMode, message: str) -> str:
    if mode == "cloudflare":
        return CLOUDFLARE_CHAT_MODEL
    if re.search(
        r"\b(code|coding|program|debug|python|javascript|typescript|sql|html|css|"
        r"api|repository|function|script|compile|stack trace)\b",
        message or "",
        re.IGNORECASE,
    ):
        return "@cf/qwen/qwen2.5-coder-32b-instruct"
    return CLOUDFLARE_CHAT_MODEL

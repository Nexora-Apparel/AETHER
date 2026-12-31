"""Deterministic provider-mode routing policy for AETHER chat.""" 
from __future__ import annotations

import re
from typing import Literal

ProviderMode = Literal["auto", "cloudflare", "openrouter", "kilo", "nvidia", "groq"]
CLOUDFLARE_CHAT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"

_ENGINEERING_INTENT = re.compile(
    r"\b(code|coding|program|debug|debugging|stack trace|traceback|compile|"
    r"refactor|implement|architecture|architect|repository|repo|pull request|"
    r"deployment|deploy|database schema|migration|unit test|test suite|"
    r"function|script|build an app|build a website|write code|fix this bug)\b",
    re.IGNORECASE,
)
_TECHNICAL_STACK = re.compile(
    r"\b(typescript|javascript|python|sql|html|css|kotlin|api)\b",
    re.IGNORECASE,
)
_ENGINEERING_ACTION = re.compile(
    r"\b(write|build|create|implement|fix|review|refactor|test|deploy|debug|"
    r"generate|migrate|optimize|integrate)\b",
    re.IGNORECASE,
)


def normalize_provider_mode(value: str | None) -> ProviderMode:
    if value in {"auto", "cloudflare", "openrouter", "kilo", "nvidia", "groq"}:
        return value
    return "auto"


def should_use_openrouter(mode: ProviderMode, message: str) -> bool:
    if mode == "cloudflare":
        return False
    if mode == "openrouter":
        return True
    if mode in {"kilo", "nvidia", "groq"}:
        return False
    text = message or ""
    return bool(
        _ENGINEERING_INTENT.search(text)
        or (_TECHNICAL_STACK.search(text) and _ENGINEERING_ACTION.search(text))
    )


def cloudflare_models_for_mode(mode: ProviderMode, message: str) -> tuple[str, ...]:
    """Return a same-provider fallback order, with the selected model first."""
    coder = "@cf/qwen/qwen2.5-coder-32b-instruct"
    if mode == "cloudflare":
        primary = CLOUDFLARE_CHAT_MODEL
    elif re.search(
        r"\b(code|coding|program|debug|python|javascript|typescript|sql|html|css|"
        r"api|repository|function|script|compile|stack trace)\b",
        message or "",
        re.IGNORECASE,
    ):
        primary = coder
    else:
        primary = CLOUDFLARE_CHAT_MODEL
    secondary = coder if primary == CLOUDFLARE_CHAT_MODEL else CLOUDFLARE_CHAT_MODEL
    return (primary, secondary)


def cloudflare_model_for_mode(mode: ProviderMode, message: str) -> str:
    """Backward-compatible primary-model selector."""
    return cloudflare_models_for_mode(mode, message)[0]

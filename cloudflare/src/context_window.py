"""Context-window packing that preserves durable memory and the active request."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def build_bounded_context(
    messages: Sequence[Mapping[str, Any]],
    *,
    protected_prefix_count: int,
    max_messages: int = 36,
    max_chars: int = 32_000,
    memory_chars: int = 2_500,
) -> list[dict[str, Any]]:
    """Keep system/memory prefix and latest request; evict oldest history first.

    The caller supplies messages in order: system prompt, optional memory notes,
    prior turns, then the current user message. Memory entries are clipped before
    old conversation turns are removed, so recent explicit context is retained.
    """
    if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)):
        raise TypeError("messages must be a sequence of message mappings")
    if len(messages) < 2:
        raise ValueError("context must include a system prompt and current message")
    if not 1 <= protected_prefix_count < len(messages):
        raise ValueError("protected_prefix_count must include system and precede current message")
    if max_messages < protected_prefix_count + 1 or max_chars <= 0 or memory_chars <= 0:
        raise ValueError("context limits are invalid")

    normalized: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping) or not isinstance(message.get("content"), str):
            raise ValueError("each context message must contain string content")
        role = message.get("role")
        if role not in {"system", "user", "assistant"}:
            raise ValueError("context contains an unsupported role")
        normalized.append(dict(message))

    prefix = normalized[:protected_prefix_count]
    for index in range(1, len(prefix)):
        content = prefix[index]["content"]
        if len(content) > memory_chars:
            prefix[index]["content"] = content[:memory_chars].rstrip() + "\n[memory note trimmed]"

    current = normalized[-1]
    history = normalized[protected_prefix_count:-1]
    max_history = max_messages - len(prefix) - 1
    if max_history < 0:
        raise ValueError("message limit cannot retain protected context")
    history = history[-max_history:] if max_history else []

    def total_chars(items: Sequence[Mapping[str, Any]]) -> int:
        return sum(len(item["content"]) for item in items)

    while history and (
        len(prefix) + len(history) + 1 > max_messages
        or total_chars(prefix) + total_chars(history) + len(current["content"]) > max_chars
    ):
        history.pop(0)

    result = [*prefix, *history, current]
    if len(result) > max_messages or total_chars(result) > max_chars:
        raise ValueError("system prompt, memory, and current request exceed context budget")
    return result

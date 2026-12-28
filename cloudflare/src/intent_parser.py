"""Conservative intent hints for AETHER's conversational workflow.

This parser never performs actions. It only labels explicit user intent so the
assistant can choose a registered tool; every mutation still requires owner
confirmation and a separately authenticated API request.
"""
from __future__ import annotations

import re
from typing import Any


_QUEUE_PATTERNS = (
    re.compile(r"^/task(?:\s|$)", re.I),
    re.compile(r"\b(?:queue|enqueue|schedule)\b.{0,80}\b(?:background task|task in the background)\b", re.I),
    re.compile(r"\b(?:run|work|execute|handle)\b.{0,50}\b(?:in the background|as a background task)\b", re.I),
)
_MEMORY_PATTERN = re.compile(r"\b(?:remember|save this|keep this in mind)\b", re.I)
_GOAL_PATTERN = re.compile(
    r"\b(?:mark|set|move|pause|complete|finish)\s+goal\s+([a-z][a-z0-9_-]{1,47})\s+(active|paused|completed|complete|done)\b",
    re.I,
)


def parse_user_intent(text: str) -> dict[str, Any]:
    """Return a non-authoritative hint; no action or persistence occurs here."""
    if not isinstance(text, str):
        raise TypeError("intent input must be text")
    clean = text.strip()
    if not clean:
        return {"kind": "conversation", "explicit": False}
    goal = _GOAL_PATTERN.search(clean)
    if goal:
        status = goal.group(2).casefold()
        status = "completed" if status in {"complete", "done"} else status
        return {
            "kind": "goal_update", "explicit": True,
            "goal_id": goal.group(1).casefold(), "status": status,
        }
    if any(pattern.search(clean) for pattern in _QUEUE_PATTERNS):
        title = re.sub(r"^/task\s*", "", clean, flags=re.I)
        title = re.sub(r"\s+", " ", title)
        return {
            "kind": "queue_task", "explicit": True,
            "title": title[:120],
        }
    if _MEMORY_PATTERN.search(clean):
        return {"kind": "save_memory", "explicit": True}
    return {"kind": "conversation", "explicit": False}

"""Fail-closed authorization decisions for agent tool calls.

This module decides whether a proposed action may proceed. It does not execute
tools, create approval tokens, or treat model output as user authorization.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ToolRisk(StrEnum):
    READ_ONLY = "read_only"
    REVERSIBLE_WRITE = "reversible_write"
    EXTERNAL_SIDE_EFFECT = "external_side_effect"
    DESTRUCTIVE = "destructive"
    FINANCIAL = "financial"


class Decision(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    risk: ToolRisk
    enabled: bool = True
    requires_network: bool = False
    required_scopes: frozenset[str] = frozenset()
    supports_idempotency_key: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("tool name must not be empty")
        if not self.description.strip():
            raise ValueError("tool description must not be empty")


@dataclass(frozen=True, slots=True)
class AuthorizationContext:
    granted_scopes: frozenset[str] = frozenset()
    # Plan steps without individual call IDs may use a named approval. Model
    # tool calls require a one-time approval bound to the exact call ID.
    approved_tool_names: frozenset[str] = frozenset()
    approved_tool_calls: frozenset[tuple[str, str]] = frozenset()
    network_available: bool = True
    allow_read_only: bool = True
    emergency_lockdown: bool = False


@dataclass(frozen=True, slots=True)
class AuthorizationDecision:
    decision: Decision
    tool_name: str
    reason: str


def authorize_tool(
    tool: ToolSpec | None,
    context: AuthorizationContext,
    *,
    call_id: str | None = None,
) -> AuthorizationDecision:
    """Return a deterministic, fail-closed decision for one proposed tool call."""
    name = tool.name if tool is not None else "<unknown>"
    if tool is None:
        return AuthorizationDecision(Decision.DENY, name, "tool is not registered")
    if context.emergency_lockdown:
        return AuthorizationDecision(Decision.DENY, name, "emergency lockdown is active")
    if not tool.enabled:
        return AuthorizationDecision(Decision.DENY, name, "tool is disabled")
    missing_scopes = tool.required_scopes - context.granted_scopes
    if missing_scopes:
        return AuthorizationDecision(
            Decision.DENY,
            name,
            "required permission scopes are not granted",
        )
    if tool.requires_network and not context.network_available:
        return AuthorizationDecision(Decision.DENY, name, "network is unavailable")
    if tool.risk is ToolRisk.READ_ONLY:
        if not context.allow_read_only:
            return AuthorizationDecision(Decision.DENY, name, "read-only automation is disabled")
        return AuthorizationDecision(Decision.ALLOW, name, "registered read-only action")
    if call_id is not None and (name, call_id) in context.approved_tool_calls:
        return AuthorizationDecision(Decision.ALLOW, name, "explicit approval recorded for this tool call")
    if call_id is None and name in context.approved_tool_names:
        return AuthorizationDecision(Decision.ALLOW, name, "explicit approval recorded for this plan tool")
    return AuthorizationDecision(
        Decision.REQUIRE_APPROVAL,
        name,
        f"{tool.risk.value} action requires explicit user approval",
    )

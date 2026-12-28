"""Validated, provider-neutral model registry and zero-budget routing policy.

The registry stores model capabilities, verified cost metadata, and cached quotas
that may be refreshed from an authoritative provider endpoint before dispatch.
No provider model IDs, prices, or quotas are hard-coded here.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from threading import RLock
from typing import Iterable

from .contracts import ModelCapabilities


class CostClass(StrEnum):
    FREE = "free"
    LOCAL = "local"
    PAID = "paid"
    UNKNOWN = "unknown"


class DataClass(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    SECRET = "secret"


@dataclass(frozen=True, slots=True)
class ModelRecord:
    provider: str
    model_id: str
    capabilities: ModelCapabilities
    cost_class: CostClass = CostClass.UNKNOWN
    # True only after the operator has verified current terms and quota.
    free_tier_verified: bool = False
    # None means unknown, not unlimited.
    remaining_free_requests: int | None = None
    context_window_tokens: int | None = None
    max_output_tokens: int | None = None
    accepted_data_classes: frozenset[DataClass] = frozenset({DataClass.PUBLIC})
    enabled: bool = True
    # True only when inference runs on the user's own device/host.
    local_execution: bool = False
    quota_refresh_required: bool = False
    # Shared provider quota pool identifier; None means model-specific quota.
    quota_bucket: str | None = None
    region: str | None = None
    notes: str | None = None

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model_id.strip():
            raise ValueError("provider and model_id must be non-empty")
        if self.quota_bucket is not None and not self.quota_bucket.strip():
            raise ValueError("quota_bucket must be non-empty when provided")
        if self.remaining_free_requests is not None and self.remaining_free_requests < 0:
            raise ValueError("remaining_free_requests cannot be negative")
        if self.context_window_tokens is not None and self.context_window_tokens <= 0:
            raise ValueError("context_window_tokens must be positive")
        if self.max_output_tokens is not None and self.max_output_tokens <= 0:
            raise ValueError("max_output_tokens must be positive")
        if self.free_tier_verified and self.cost_class is not CostClass.FREE:
            raise ValueError("verified free tier requires cost_class=FREE")
        if self.quota_refresh_required and (
            self.cost_class is not CostClass.FREE or not self.free_tier_verified
        ):
            raise ValueError("live quota refresh requires a verified free model")
        if self.cost_class is CostClass.LOCAL and not self.local_execution:
            raise ValueError("local cost class requires local_execution=True")
        if self.local_execution and self.cost_class is not CostClass.LOCAL:
            raise ValueError("local_execution requires cost_class=LOCAL")


@dataclass(frozen=True, slots=True)
class RoutingPolicy:
    zero_budget_only: bool = True
    allow_unknown_cost: bool = False
    require_verified_free_tier: bool = True
    require_known_remaining_quota: bool = True
    allow_local_inference: bool = True
    allowed_data_classes: frozenset[DataClass] = frozenset({DataClass.PUBLIC})
    minimum_context_tokens: int = 1

    def __post_init__(self) -> None:
        if self.minimum_context_tokens <= 0:
            raise ValueError("minimum_context_tokens must be positive")


class ModelRegistry:
    """In-memory registry; persistence belongs to AETHER's storage layer."""

    def __init__(self, records: Iterable[ModelRecord] = ()) -> None:
        self._records: dict[tuple[str, str], ModelRecord] = {}
        self._lock = RLock()
        for record in records:
            self.register(record)

    def register(self, record: ModelRecord) -> None:
        key = (record.provider.casefold(), record.model_id.casefold())
        with self._lock:
            if key in self._records:
                raise ValueError(f"duplicate model registration: {record.provider}/{record.model_id}")
            self._records[key] = record

    def get(self, provider: str, model_id: str) -> ModelRecord | None:
        with self._lock:
            return self._records.get((provider.casefold(), model_id.casefold()))

    def reserve_request(self, provider: str, model_id: str) -> ModelRecord | None:
        """Reserve a known free request or authorize local execution without quota."""
        key = (provider.casefold(), model_id.casefold())
        with self._lock:
            record = self._records.get(key)
            if record is None or not record.enabled:
                return None
            if record.cost_class is CostClass.LOCAL:
                return record if record.local_execution else None
            if (
                record.cost_class is not CostClass.FREE
                or not record.free_tier_verified
                or record.remaining_free_requests is None
                or record.remaining_free_requests <= 0
            ):
                return None
            updated = replace(
                record,
                remaining_free_requests=record.remaining_free_requests - 1,
            )
            self._records[key] = updated
            return updated

    def refresh_free_quota(
        self, provider: str, model_id: str, remaining_requests: int
    ) -> ModelRecord:
        """Replace a cached free quota with a provider-reported live value."""
        if isinstance(remaining_requests, bool) or not isinstance(remaining_requests, int):
            raise ValueError("remaining_requests must be a non-negative integer")
        if remaining_requests < 0:
            raise ValueError("remaining_requests must be a non-negative integer")
        key = (provider.casefold(), model_id.casefold())
        with self._lock:
            record = self._records.get(key)
            if (
                record is None
                or record.cost_class is not CostClass.FREE
                or not record.free_tier_verified
                or not record.quota_refresh_required
            ):
                raise ValueError("model is not configured for live free-quota refresh")
            updated = replace(record, remaining_free_requests=remaining_requests)
            self._records[key] = updated
            return updated

    def consume_free_request(self, provider: str, model_id: str) -> ModelRecord | None:
        """Backward-compatible alias for quota reservation."""
        return self.reserve_request(provider, model_id)

    def eligible(
        self,
        policy: RoutingPolicy,
        *,
        required_data_class: DataClass = DataClass.PUBLIC,
        required_context_tokens: int = 1,
        require_tool_calling: bool = False,
        require_vision: bool = False,
    ) -> tuple[ModelRecord, ...]:
        if required_context_tokens <= 0:
            raise ValueError("required_context_tokens must be positive")
        if required_data_class not in policy.allowed_data_classes:
            return ()
        matches: list[ModelRecord] = []
        with self._lock:
            records = tuple(self._records.values())
        for record in records:
            if not record.enabled or required_data_class not in record.accepted_data_classes:
                continue
            if record.context_window_tokens is not None and record.context_window_tokens < max(
                required_context_tokens, policy.minimum_context_tokens
            ):
                continue
            if record.context_window_tokens is None and required_context_tokens > policy.minimum_context_tokens:
                continue
            if require_tool_calling and not record.capabilities.tool_calling:
                continue
            if require_vision and not record.capabilities.vision:
                continue
            if record.cost_class is CostClass.LOCAL:
                if not policy.allow_local_inference or not record.local_execution:
                    continue
            else:
                if policy.zero_budget_only and record.cost_class is not CostClass.FREE:
                    continue
                if record.cost_class is CostClass.UNKNOWN and not policy.allow_unknown_cost:
                    continue
                if policy.require_verified_free_tier and not record.free_tier_verified:
                    continue
                if (
                    policy.require_known_remaining_quota
                    and record.remaining_free_requests is None
                    and not record.quota_refresh_required
                ):
                    continue
                if record.remaining_free_requests == 0 and not record.quota_refresh_required:
                    continue
            matches.append(record)
        return tuple(matches)

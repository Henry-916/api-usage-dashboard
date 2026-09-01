from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any


@dataclass(slots=True)
class AccountSnapshot:
    provider: str
    provider_name: str
    currency_label: str
    collected_at: str
    balance: float | None = None
    total_cost: float | None = None
    today_cost: float | None = None
    total_actual_cost: float | None = None
    today_actual_cost: float | None = None
    total_requests: int | None = None
    today_requests: int | None = None
    total_tokens: int | None = None
    today_tokens: int | None = None
    total_input_tokens: int | None = None
    today_input_tokens: int | None = None
    total_output_tokens: int | None = None
    today_output_tokens: int | None = None
    total_cache_read_tokens: int | None = None
    today_cache_read_tokens: int | None = None
    total_cache_creation_tokens: int | None = None
    today_cache_creation_tokens: int | None = None
    rpm: float | None = None
    tpm: float | None = None
    average_duration_ms: float | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def error_snapshot(
        cls,
        *,
        provider: str,
        provider_name: str,
        currency_label: str,
        error: str,
    ) -> "AccountSnapshot":
        return cls(
            provider=provider,
            provider_name=provider_name,
            currency_label=currency_label,
            collected_at=datetime.now(timezone.utc).isoformat(),
            error=error,
        )


@dataclass(slots=True)
class UsageRecord:
    provider: str
    provider_name: str
    id: str | int | None
    created_at: str | None
    api_key_name: str | None
    model: str | None
    reasoning_effort: str | None
    endpoint: str | None
    request_type: str | None
    billing_mode: str | None
    input_tokens: int | None
    output_tokens: int | None
    cache_read_tokens: int | None
    cache_creation_tokens: int | None
    actual_cost: float | None
    total_cost: float | None
    first_token_ms: float | None
    duration_ms: float | None
    group: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ModelUsageStat:
    provider: str
    provider_name: str
    model: str
    requests: int
    total_tokens: int
    actual_cost: float | None
    standard_cost: float | None
    cost_group: str
    currency_label: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_creation_tokens: int | None = None
    cache_read_tokens: int | None = None
    input_actual_cost: float | None = None
    output_actual_cost: float | None = None
    cache_creation_actual_cost: float | None = None
    cache_read_actual_cost: float | None = None


@dataclass(slots=True)
class TokenTrendPoint:
    provider: str
    provider_name: str
    date: str
    input_tokens: int
    output_tokens: int
    cache_creation_tokens: int
    cache_read_tokens: int
    actual_cost: float | None
    standard_cost: float | None
    cost_group: str
    currency_label: str

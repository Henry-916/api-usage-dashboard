from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from .models import ModelUsageStat, TokenTrendPoint


@dataclass(slots=True)
class _CostAccumulator:
    labels: set[str]
    actual_sum: float = 0.0
    standard_sum: float = 0.0
    actual_complete: bool = True
    standard_complete: bool = True

    def add(self, *, label: str, actual: float | None, standard: float | None) -> None:
        self.labels.add(label)
        if actual is None:
            self.actual_complete = False
        else:
            self.actual_sum += actual
        if standard is None:
            self.standard_complete = False
        else:
            self.standard_sum += standard

    def to_dict(self, group: str) -> dict:
        return {
            "group": group,
            "labels": sorted(self.labels),
            "actual": self.actual_sum if self.actual_complete else None,
            "standard": self.standard_sum if self.standard_complete else None,
        }


def calculate_cache_hit_rate(*, input_tokens: int, cache_read_tokens: int, cache_creation_tokens: int) -> float:
    denominator = input_tokens + cache_read_tokens + cache_creation_tokens
    if denominator <= 0:
        return 0.0
    return cache_read_tokens / denominator * 100.0


def _nullable_sum(rows: Iterable[ModelUsageStat], field: str) -> float | None:
    values = [getattr(row, field) for row in rows]
    if any(value is None for value in values):
        return None
    return sum(float(value) for value in values)


def _nullable_int_sum(rows: Iterable[ModelUsageStat], field: str) -> int | None:
    values = [getattr(row, field) for row in rows]
    if any(value is None for value in values):
        return None
    return sum(int(value) for value in values)


def _cost_groups_for_model(rows: Iterable[ModelUsageStat]) -> list[dict]:
    by_group: dict[str, list[ModelUsageStat]] = defaultdict(list)
    for row in rows:
        by_group[row.cost_group].append(row)
    result: list[dict] = []
    for group in sorted(by_group):
        group_rows = by_group[group]
        accumulator = _CostAccumulator(labels=set())
        for row in group_rows:
            accumulator.add(label=row.currency_label, actual=row.actual_cost, standard=row.standard_cost)
        item = accumulator.to_dict(group)
        item["actual_breakdown"] = {
            "input": _nullable_sum(group_rows, "input_actual_cost"),
            "output": _nullable_sum(group_rows, "output_actual_cost"),
            "cache_creation": _nullable_sum(group_rows, "cache_creation_actual_cost"),
            "cache_read": _nullable_sum(group_rows, "cache_read_actual_cost"),
        }
        result.append(item)
    return result


def _cost_groups_for_trend(rows: Iterable[TokenTrendPoint]) -> list[dict]:
    groups: dict[str, _CostAccumulator] = {}
    for row in rows:
        accumulator = groups.setdefault(row.cost_group, _CostAccumulator(labels=set()))
        accumulator.add(label=row.currency_label, actual=row.actual_cost, standard=row.standard_cost)
    return [groups[key].to_dict(key) for key in sorted(groups)]


def merge_model_stats(rows: Iterable[ModelUsageStat]) -> list[dict]:
    by_model: dict[str, list[ModelUsageStat]] = defaultdict(list)
    for row in rows:
        if row.requests <= 0 and row.total_tokens <= 0:
            continue
        by_model[row.model].append(row)
    result: list[dict] = []
    for model, group_rows in by_model.items():
        input_tokens = _nullable_int_sum(group_rows, "input_tokens")
        output_tokens = _nullable_int_sum(group_rows, "output_tokens")
        cache_creation_tokens = _nullable_int_sum(group_rows, "cache_creation_tokens")
        cache_read_tokens = _nullable_int_sum(group_rows, "cache_read_tokens")
        cache_hit_rate = None
        if input_tokens is not None and cache_creation_tokens is not None and cache_read_tokens is not None:
            cache_hit_rate = calculate_cache_hit_rate(
                input_tokens=input_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
            )
        result.append({
            "model": model,
            "requests": sum(row.requests for row in group_rows),
            "total_tokens": sum(row.total_tokens for row in group_rows),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_tokens": cache_creation_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_hit_rate": cache_hit_rate,
            "costs": _cost_groups_for_model(group_rows),
        })
    result.sort(key=lambda item: (-item["total_tokens"], item["model"].lower(), item["model"]))
    return result


def merge_trend_buckets(rows: Iterable[TokenTrendPoint]) -> list[dict]:
    by_date: dict[str, list[TokenTrendPoint]] = defaultdict(list)
    for row in rows:
        by_date[row.date].append(row)
    result: list[dict] = []
    for date, group_rows in by_date.items():
        input_tokens = sum(row.input_tokens for row in group_rows)
        output_tokens = sum(row.output_tokens for row in group_rows)
        cache_creation_tokens = sum(row.cache_creation_tokens for row in group_rows)
        cache_read_tokens = sum(row.cache_read_tokens for row in group_rows)
        result.append({
            "date": date,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_tokens": cache_creation_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_hit_rate": calculate_cache_hit_rate(
                input_tokens=input_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_creation_tokens=cache_creation_tokens,
            ),
            "costs": _cost_groups_for_trend(group_rows),
        })
    result.sort(key=lambda item: item["date"])
    return result


def cost_capability(items: Iterable[dict]) -> dict:
    groups: set[str] = set()
    labels_by_group: dict[str, set[str]] = defaultdict(set)
    any_unknown_actual = False
    for item in items:
        for cost in item.get("costs", []):
            group = cost.get("group")
            if not group:
                continue
            groups.add(group)
            for label in cost.get("labels", []):
                labels_by_group[group].add(label)
            if cost.get("actual") is None:
                any_unknown_actual = True
    ordered = [{"group": group, "labels": sorted(labels_by_group[group])} for group in sorted(groups)]
    return {"comparable": len(groups) == 1 and not any_unknown_actual, "groups": ordered}


def select_recommended_model(items: Iterable[dict], *, configured_model: str | None, latest_model: str | None) -> str | None:
    materialized = list(items)
    available = {str(item.get("model") or "") for item in materialized}
    available.discard("")
    if not available:
        return None
    if configured_model and configured_model in available:
        return configured_model
    if latest_model and latest_model in available:
        return latest_model
    ranked = sorted(materialized, key=lambda item: (-int(item.get("total_tokens") or 0), str(item.get("model") or "").lower(), str(item.get("model") or "")))
    return ranked[0]["model"] if ranked else sorted(available)[0]

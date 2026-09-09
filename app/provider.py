from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import urlsplit

import httpx

from .browser_auth import CredentialSource
from .config import ProviderConfig, TIMEZONE
from .models import AccountSnapshot, ModelUsageStat, TokenTrendPoint, UsageRecord


class ProviderError(RuntimeError):
    pass


_TREND_HTTP_CONCURRENCY = 6
_TREND_HTTP_LIMITER = asyncio.Semaphore(_TREND_HTTP_CONCURRENCY)


def _unwrap(payload: Any) -> Any:
    current = payload
    for _ in range(3):
        if not isinstance(current, dict):
            return current
        if "data" in current and isinstance(current["data"], (dict, list)):
            current = current["data"]
            continue
        if "result" in current and isinstance(current["result"], (dict, list)):
            current = current["result"]
            continue
        break
    return current


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _integer(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _with_filters(params: dict[str, Any], filters: dict[str, Any] | None, *, exclude: Iterable[str] = ()) -> dict[str, Any]:
    excluded = set(exclude)
    for key, value in (filters or {}).items():
        if key in excluded or value is None or value == "":
            continue
        params[key] = value
    return params


class UsageProviderClient:
    def __init__(self, config: ProviderConfig, credential_source: CredentialSource, *, transport: httpx.AsyncBaseTransport | None = None, timeout: float = 15.0) -> None:
        self.config = config
        self.credential_source = credential_source
        self._client = httpx.AsyncClient(base_url=config.base_url, timeout=timeout, transport=transport, follow_redirects=True)

    async def close(self) -> None:
        await self._client.aclose()

    async def _headers(self) -> dict[str, str]:
        credentials = await self.credential_source.get_credentials(self.config.slug)
        if credentials is None:
            raise ProviderError("login required")
        parsed = urlsplit(self.config.dashboard_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        headers = {
            "Authorization": credentials.authorization,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "X-User-UI-Request": "true",
            "Content-Type": "application/json",
            "Origin": origin,
            "Referer": self.config.dashboard_url,
        }
        if credentials.device_id:
            headers["X-Device-ID"] = credentials.device_id
        return headers

    async def _get(self, path: str, *, params: dict[str, Any] | None = None, limiter: asyncio.Semaphore | None = None) -> Any:
        query = dict(params or {})
        query.setdefault("timezone", TIMEZONE)
        for attempt in range(2):
            headers = await self._headers()
            if limiter is None:
                response = await self._client.get(path, params=query, headers=headers)
            else:
                await limiter.acquire()
                try:
                    response = await self._client.get(path, params=query, headers=headers)
                finally:
                    limiter.release()
            if response.status_code not in (401, 403):
                response.raise_for_status()
                try:
                    return _unwrap(response.json())
                except ValueError as exc:
                    raise ProviderError("upstream returned non-JSON response") from exc
            if attempt == 0:
                refreshed = await self.credential_source.refresh_credentials(self.config.slug, headers.get("Authorization"))
                if refreshed is not None:
                    continue
            raise ProviderError(f"authentication expired ({response.status_code}); login required")
        raise ProviderError("request failed")

    async def get_snapshot(self) -> AccountSnapshot:
        try:
            user, stats = await asyncio.gather(self._get("/auth/me"), self._get("/usage/dashboard/stats"))
            user = user if isinstance(user, dict) else {}
            stats = stats if isinstance(stats, dict) else {}
            return AccountSnapshot(
                provider=self.config.slug, provider_name=self.config.name, currency_label=self.config.currency_label,
                collected_at=datetime.now(timezone.utc).isoformat(), balance=_number(user.get("balance")),
                total_cost=_number(stats.get("total_cost")), today_cost=_number(stats.get("today_cost")),
                total_actual_cost=_number(stats.get("total_actual_cost")), today_actual_cost=_number(stats.get("today_actual_cost")),
                total_requests=_integer(stats.get("total_requests")), today_requests=_integer(stats.get("today_requests")),
                total_tokens=_integer(stats.get("total_tokens")), today_tokens=_integer(stats.get("today_tokens")),
                total_input_tokens=_integer(stats.get("total_input_tokens")), today_input_tokens=_integer(stats.get("today_input_tokens")),
                total_output_tokens=_integer(stats.get("total_output_tokens")), today_output_tokens=_integer(stats.get("today_output_tokens")),
                total_cache_read_tokens=_integer(stats.get("total_cache_read_tokens")), today_cache_read_tokens=_integer(stats.get("today_cache_read_tokens")),
                total_cache_creation_tokens=_integer(stats.get("total_cache_creation_tokens")), today_cache_creation_tokens=_integer(stats.get("today_cache_creation_tokens")),
                rpm=_number(stats.get("rpm")), tpm=_number(stats.get("tpm")), average_duration_ms=_number(stats.get("average_duration_ms")),
            )
        except (httpx.HTTPError, ProviderError) as exc:
            return AccountSnapshot.error_snapshot(provider=self.config.slug, provider_name=self.config.name, currency_label=self.config.currency_label, error=str(exc))

    def _parse_usage_record(self, item: dict[str, Any]) -> UsageRecord:
        api_key = item.get("api_key") if isinstance(item.get("api_key"), dict) else {}
        raw_group = item.get("group")
        group = raw_group.get("name") if isinstance(raw_group, dict) else raw_group if isinstance(raw_group, str) else None
        return UsageRecord(
            provider=self.config.slug, provider_name=self.config.name, id=item.get("id"), created_at=item.get("created_at"),
            api_key_name=api_key.get("name"), model=item.get("model"), reasoning_effort=item.get("reasoning_effort"),
            endpoint=item.get("inbound_endpoint"), request_type=item.get("request_type"), billing_mode=item.get("billing_mode"),
            input_tokens=_integer(item.get("input_tokens")), output_tokens=_integer(item.get("output_tokens")),
            cache_read_tokens=_integer(item.get("cache_read_tokens")), cache_creation_tokens=_integer(item.get("cache_creation_tokens")),
            actual_cost=_number(item.get("actual_cost")), total_cost=_number(item.get("total_cost")),
            first_token_ms=_number(item.get("first_token_ms")), duration_ms=_number(item.get("duration_ms")),
            group=group,
        )

    async def get_recent_usage(self, *, limit: int = 20, start_date: str | None = None, end_date: str | None = None, filters: dict[str, Any] | None = None) -> list[UsageRecord]:
        params: dict[str, Any] = {"page": 1, "page_size": min(max(limit, 1), 100), "sort_by": "created_at", "sort_order": "desc"}
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        _with_filters(params, filters)
        payload = await self._get("/usage", params=params)
        if not isinstance(payload, dict):
            return []
        items = payload.get("items", [])
        if not isinstance(items, list):
            return []
        return [self._parse_usage_record(item) for item in items if isinstance(item, dict)]

    async def get_latest_usage_model(self, *, start_date: str, end_date: str, filters: dict[str, Any] | None = None) -> UsageRecord | None:
        records = await self.get_recent_usage(limit=1, start_date=start_date, end_date=end_date, filters=filters)
        for record in records:
            if record.model and record.model.strip():
                return record
        return None

    async def _get_model_actual_cost_breakdowns(self, *, start_date: str, end_date: str, filters: dict[str, Any] | None = None) -> dict[str, dict[str, float | None]]:
        component_fields = {
            "input_actual_cost": "input_cost",
            "output_actual_cost": "output_cost",
            "cache_creation_actual_cost": "cache_creation_cost",
            "cache_read_actual_cost": "cache_read_cost",
        }
        sums: dict[str, dict[str, float]] = {}
        complete: dict[str, dict[str, bool]] = {}
        page = 1
        page_size = 100
        max_pages = 5
        while True:
            params: dict[str, Any] = {
                "page": page, "page_size": page_size, "sort_by": "created_at", "sort_order": "desc",
                "start_date": start_date, "end_date": end_date,
            }
            _with_filters(params, filters, exclude={"model", "model_source"})
            payload = await self._get("/usage", params=params)
            if not isinstance(payload, dict):
                break
            items = payload.get("items", [])
            if not isinstance(items, list) or not items:
                break
            for item in items:
                if not isinstance(item, dict):
                    continue
                model = str(item.get("requested_model") or item.get("model") or "").strip()
                if not model:
                    continue
                model_sums = sums.setdefault(model, {key: 0.0 for key in component_fields})
                model_complete = complete.setdefault(model, {key: True for key in component_fields})
                actual_cost = _number(item.get("actual_cost"))
                total_cost = _number(item.get("total_cost"))
                ratio: float | None = None
                if actual_cost is not None and total_cost is not None:
                    if total_cost > 0:
                        ratio = actual_cost / total_cost
                    elif total_cost == 0 and actual_cost == 0:
                        ratio = 0.0
                for target, source in component_fields.items():
                    component_cost = _number(item.get(source))
                    if component_cost is None or ratio is None:
                        model_complete[target] = False
                    else:
                        model_sums[target] += component_cost * ratio
            pages = _integer(payload.get("pages"))
            total = _integer(payload.get("total"))
            exhausted = (pages is not None and page >= pages) or (total is not None and page * page_size >= total) or len(items) < page_size
            if exhausted:
                break
            if page >= max_pages:
                return {}
            page += 1
        return {
            model: {key: values[key] if complete[model][key] else None for key in component_fields}
            for model, values in sums.items()
        }

    async def get_dashboard_models(self, *, start_date: str, end_date: str, filters: dict[str, Any] | None = None) -> list[ModelUsageStat]:
        params: dict[str, Any] = {"start_date": start_date, "end_date": end_date, "model_source": "requested"}
        _with_filters(params, filters, exclude={"model", "model_source"})
        payload = await self._get("/usage/dashboard/models", params=params)
        if not isinstance(payload, dict):
            return []
        items = payload.get("models", [])
        if not isinstance(items, list):
            return []
        result: list[ModelUsageStat] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            model = str(item.get("model") or "").strip()
            if not model:
                continue
            input_tokens = _integer(item.get("input_tokens"))
            output_tokens = _integer(item.get("output_tokens"))
            cache_creation_tokens = _integer(item.get("cache_creation_tokens"))
            cache_read_tokens = _integer(item.get("cache_read_tokens"))
            result.append(ModelUsageStat(
                provider=self.config.slug, provider_name=self.config.name, model=model,
                requests=max(0, _integer(item.get("requests")) or 0), total_tokens=max(0, _integer(item.get("total_tokens")) or 0),
                actual_cost=_number(item.get("actual_cost")), standard_cost=_number(item.get("cost")),
                cost_group=self.config.cost_group, currency_label=self.config.currency_label,
                input_tokens=max(0, input_tokens) if input_tokens is not None else None,
                output_tokens=max(0, output_tokens) if output_tokens is not None else None,
                cache_creation_tokens=max(0, cache_creation_tokens) if cache_creation_tokens is not None else None,
                cache_read_tokens=max(0, cache_read_tokens) if cache_read_tokens is not None else None,
            ))
        if not result:
            return result
        try:
            breakdowns = await self._get_model_actual_cost_breakdowns(start_date=start_date, end_date=end_date, filters=filters)
        except (httpx.HTTPError, ProviderError):
            breakdowns = {}
        for row in result:
            breakdown = breakdowns.get(row.model)
            if not breakdown:
                continue
            row.input_actual_cost = breakdown["input_actual_cost"]
            row.output_actual_cost = breakdown["output_actual_cost"]
            row.cache_creation_actual_cost = breakdown["cache_creation_actual_cost"]
            row.cache_read_actual_cost = breakdown["cache_read_actual_cost"]
        return result

    async def get_token_trend(self, *, start_date: str, end_date: str, granularity: str, model: str, filters: dict[str, Any] | None = None) -> list[TokenTrendPoint]:
        params: dict[str, Any] = {
            "start_date": start_date, "end_date": end_date, "granularity": granularity, "model": model,
            "include_trend": "true", "include_model_stats": "false", "include_group_stats": "false",
        }
        _with_filters(params, filters, exclude={"model", "granularity"})
        payload = await self._get("/usage/dashboard/snapshot-v2", params=params, limiter=_TREND_HTTP_LIMITER)
        if not isinstance(payload, dict):
            return []
        items = payload.get("trend", [])
        if not isinstance(items, list):
            return []
        result: list[TokenTrendPoint] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            date = str(item.get("date") or "").strip()
            if not date:
                continue
            result.append(TokenTrendPoint(
                provider=self.config.slug, provider_name=self.config.name, date=date,
                input_tokens=max(0, _integer(item.get("input_tokens")) or 0), output_tokens=max(0, _integer(item.get("output_tokens")) or 0),
                cache_creation_tokens=max(0, _integer(item.get("cache_creation_tokens")) or 0), cache_read_tokens=max(0, _integer(item.get("cache_read_tokens")) or 0),
                actual_cost=_number(item.get("actual_cost")), standard_cost=_number(item.get("cost")),
                cost_group=self.config.cost_group, currency_label=self.config.currency_label,
            ))
        return result

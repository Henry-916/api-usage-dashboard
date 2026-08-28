from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .analytics import cost_capability, merge_model_stats, merge_trend_buckets, select_recommended_model
from .browser_auth import BrowserAuthManager
from .config import DEFAULT_TREND_MODEL, PROVIDERS, TIMEZONE, ProviderConfig
from .db import SnapshotStore
from .provider import UsageProviderClient


class AnalyticsUnavailable(RuntimeError):
    def __init__(self, payload: dict) -> None:
        super().__init__("all analytics providers failed")
        self.payload = payload


def build_analytics_range(timezone_name: str = TIMEZONE, *, days: int = 1) -> dict[str, str]:
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"invalid timezone: {timezone_name}") from exc
    now_local = datetime.now(zone)
    return {"start_date": (now_local.date() - timedelta(days=days)).isoformat(), "end_date": now_local.date().isoformat(), "granularity": "hour", "timezone": timezone_name}


class DashboardService:
    def __init__(self, store: SnapshotStore, auth_manager: BrowserAuthManager, *, clients: Mapping[str, Any] | None = None, providers: Sequence[ProviderConfig] = PROVIDERS) -> None:
        self.store = store
        self.auth_manager = auth_manager
        self.providers = tuple(providers)
        self.clients = dict(clients) if clients is not None else {cfg.slug: UsageProviderClient(cfg, auth_manager) for cfg in self.providers}
        self._config_by_slug = {cfg.slug: cfg for cfg in self.providers}
        self._provider_order = {cfg.slug: index for index, cfg in enumerate(self.providers)}
        self._refresh_lock = asyncio.Lock()

    async def close(self) -> None:
        closers = []
        for client in self.clients.values():
            close = getattr(client, "close", None)
            if close is not None:
                closers.append(close())
        if closers:
            await asyncio.gather(*closers, return_exceptions=True)

    def _decorate_snapshot(self, row: Mapping[str, Any]) -> dict[str, Any]:
        item = dict(row)
        provider = item.get("provider")
        cfg = self._config_by_slug.get(provider) if isinstance(provider, str) else None
        if cfg is not None:
            item["currency_label"] = cfg.currency_label
            item["cost_group"] = cfg.cost_group
        else:
            item.setdefault("cost_group", None)
        return item

    async def refresh(self) -> list[dict]:
        async with self._refresh_lock:
            snapshots = await asyncio.gather(*(client.get_snapshot() for client in self.clients.values()))
            await self.store.save_many(list(snapshots))
            return [self._decorate_snapshot(item.to_dict()) for item in snapshots]

    async def dashboard(self) -> list[dict]:
        rows = await self.store.latest()
        if not rows:
            return await self.refresh()
        rows = [self._decorate_snapshot(row) for row in rows]
        return sorted(rows, key=lambda row: self._provider_order.get(row["provider"], len(self._provider_order)))

    async def recent_usage(self, *, limit: int = 40) -> dict:
        """Return recent usage records with partial-failure envelope.

        At least one provider must succeed; all providers failing raises
        ``AnalyticsUnavailable`` (mapped to HTTP 503 by the route).  A
        successful provider that simply has no records still counts as a
        success, so ``items`` may be empty while ``partial`` is ``False``.
        """
        per_provider = min(max(limit, 1), 100)

        async def one(cfg: ProviderConfig):
            client = self.clients[cfg.slug]
            try:
                value = await client.get_recent_usage(limit=per_provider)
                return cfg, value, None
            except Exception as exc:
                return cfg, None, str(exc)

        raw = await asyncio.gather(*(one(cfg) for cfg in self.providers))
        statuses: list[dict] = []
        successes: list[tuple[ProviderConfig, list[UsageRecord]]] = []
        for cfg, value, error in raw:
            ok = error is None
            statuses.append({"slug": cfg.slug, "ok": ok, "error": error})
            if ok and value is not None:
                successes.append((cfg, value))

        records = [record for _, provider_records in successes for record in provider_records]

        def sort_key(record: UsageRecord) -> float:
            raw_ts = record.created_at or ""
            try:
                return datetime.fromisoformat(raw_ts.replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                return 0.0

        records.sort(key=sort_key, reverse=True)
        result = []
        for record in records[:limit]:
            item = record.to_dict()
            cfg = self._config_by_slug.get(record.provider)
            item["currency_label"] = cfg.currency_label if cfg else None
            item["cost_group"] = cfg.cost_group if cfg else None
            result.append(item)

        envelope = {
            "items": result,
            "partial": any(not item["ok"] for item in statuses),
            "providers": statuses,
        }
        self._ensure_available(envelope=envelope, successes=successes)
        return envelope

    def provider_status(self) -> list[dict]:
        auth_by_slug = {item["slug"]: item for item in self.auth_manager.status()}
        return [{
            "slug": cfg.slug, "name": cfg.name, "base_url": cfg.base_url, "dashboard_url": cfg.dashboard_url,
            "currency_label": cfg.currency_label, "cost_group": cfg.cost_group, "requires_device_id": cfg.requires_device_id,
            "authenticated": auth_by_slug.get(cfg.slug, {}).get("authenticated", False), "captured_at": auth_by_slug.get(cfg.slug, {}).get("captured_at"),
            "device_id_captured": auth_by_slug.get(cfg.slug, {}).get("device_id_captured", False),
        } for cfg in self.providers]

    async def open_login(self, provider_slug: str) -> list[dict]:
        await self.auth_manager.open_provider(provider_slug, focus=True)
        return self.provider_status()

    async def _collect(self, method_name: str, **kwargs) -> tuple[list[tuple[ProviderConfig, Any]], list[dict]]:
        async def one(cfg: ProviderConfig):
            client = self.clients[cfg.slug]
            try:
                value = await getattr(client, method_name)(**kwargs)
                return cfg, value, None
            except Exception as exc:
                return cfg, None, str(exc)
        raw = await asyncio.gather(*(one(cfg) for cfg in self.providers))
        successes: list[tuple[ProviderConfig, Any]] = []
        statuses: list[dict] = []
        for cfg, value, error in raw:
            ok = error is None
            statuses.append({"slug": cfg.slug, "ok": ok, "error": error})
            if ok:
                successes.append((cfg, value))
        return successes, statuses

    @staticmethod
    def _ensure_available(*, envelope: dict, successes: list[tuple[ProviderConfig, Any]]) -> None:
        if not successes:
            raise AnalyticsUnavailable(envelope)

    async def _latest_model(self, *, start_date: str, end_date: str, filters: dict[str, Any] | None) -> str | None:
        async def one(cfg: ProviderConfig):
            try:
                return await self.clients[cfg.slug].get_latest_usage_model(start_date=start_date, end_date=end_date, filters=filters)
            except Exception:
                return None
        records = await asyncio.gather(*(one(cfg) for cfg in self.providers))
        valid = []
        for record in records:
            if record is None or not record.model or not record.created_at:
                continue
            try:
                stamp = datetime.fromisoformat(record.created_at.replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                continue
            valid.append((stamp, record.model))
        valid.sort(reverse=True)
        return valid[0][1] if valid else None

    async def analytics_models(self, *, filters: dict[str, Any] | None = None) -> dict:
        range_info = build_analytics_range(days=0)
        successes, statuses = await self._collect("get_dashboard_models", start_date=range_info["start_date"], end_date=range_info["end_date"], filters=filters)
        rows = [row for _, provider_rows in successes for row in provider_rows]
        items = merge_model_stats(rows)
        envelope = {
            "range": {key: range_info[key] for key in ("start_date", "end_date", "timezone")},
            "recommended_model": None, "items": items, "cost_capability": cost_capability(items),
            "partial": any(not item["ok"] for item in statuses), "providers": statuses,
        }
        self._ensure_available(envelope=envelope, successes=successes)
        available = {item["model"] for item in items}
        latest_model = None
        if not DEFAULT_TREND_MODEL or DEFAULT_TREND_MODEL not in available:
            latest_model = await self._latest_model(start_date=range_info["start_date"], end_date=range_info["end_date"], filters=filters)
        envelope["recommended_model"] = select_recommended_model(items, configured_model=DEFAULT_TREND_MODEL, latest_model=latest_model)
        return envelope

    async def analytics_token_trend(self, *, model: str, filters: dict[str, Any] | None = None) -> dict:
        range_info = build_analytics_range()
        successes, statuses = await self._collect(
            "get_token_trend", start_date=range_info["start_date"], end_date=range_info["end_date"],
            granularity=range_info["granularity"], model=model, filters=filters,
        )
        rows = [row for _, provider_rows in successes for row in provider_rows]
        items = merge_trend_buckets(rows)
        envelope = {"model": model, "range": range_info, "items": items, "partial": any(not item["ok"] for item in statuses), "providers": statuses}
        self._ensure_available(envelope=envelope, successes=successes)
        return envelope

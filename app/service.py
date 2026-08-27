from __future__ import annotations

import asyncio
from datetime import datetime

from .browser_auth import BrowserAuthManager
from .config import PROVIDERS
from .db import SnapshotStore
from .provider import UsageProviderClient


class DashboardService:
    def __init__(self, store: SnapshotStore, auth_manager: BrowserAuthManager) -> None:
        self.store = store
        self.auth_manager = auth_manager
        self.clients = {
            cfg.slug: UsageProviderClient(cfg, auth_manager) for cfg in PROVIDERS
        }
        self._provider_order = {cfg.slug: index for index, cfg in enumerate(PROVIDERS)}
        self._refresh_lock = asyncio.Lock()

    async def close(self) -> None:
        await asyncio.gather(*(client.close() for client in self.clients.values()))

    async def refresh(self) -> list[dict]:
        async with self._refresh_lock:
            snapshots = await asyncio.gather(*(client.get_snapshot() for client in self.clients.values()))
            await self.store.save_many(list(snapshots))
            return [item.to_dict() for item in snapshots]

    async def dashboard(self) -> list[dict]:
        rows = await self.store.latest()
        if not rows:
            return await self.refresh()
        return sorted(rows, key=lambda row: self._provider_order.get(row["provider"], len(self._provider_order)))

    async def recent_usage(self, *, limit: int = 40) -> list[dict]:
        per_provider = min(max(limit, 1), 100)

        async def safe_fetch(client: UsageProviderClient):
            try:
                return await client.get_recent_usage(limit=per_provider)
            except Exception:
                return []

        groups = await asyncio.gather(*(safe_fetch(client) for client in self.clients.values()))
        records = [record for group in groups for record in group]

        def sort_key(record):
            raw = record.created_at or ""
            try:
                return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
            except ValueError:
                return 0.0

        records.sort(key=sort_key, reverse=True)
        return [record.to_dict() for record in records[:limit]]

    def provider_status(self) -> list[dict]:
        auth_by_slug = {item["slug"]: item for item in self.auth_manager.status()}
        return [
            {
                "slug": cfg.slug,
                "name": cfg.name,
                "base_url": cfg.base_url,
                "dashboard_url": cfg.dashboard_url,
                "currency_label": cfg.currency_label,
                "requires_device_id": cfg.requires_device_id,
                "authenticated": auth_by_slug.get(cfg.slug, {}).get("authenticated", False),
                "captured_at": auth_by_slug.get(cfg.slug, {}).get("captured_at"),
                "device_id_captured": auth_by_slug.get(cfg.slug, {}).get("device_id_captured", False),
            }
            for cfg in PROVIDERS
        ]

    async def open_login(self, provider_slug: str) -> list[dict]:
        await self.auth_manager.open_provider(provider_slug, focus=True)
        return self.provider_status()

from datetime import datetime, timezone

import pytest

from app.db import SnapshotStore
from app.models import AccountSnapshot
from app.service import DashboardService


class FakeAuthManager:
    def status(self):
        return []


def make_snapshot(provider: str) -> AccountSnapshot:
    return AccountSnapshot(
        provider=provider,
        provider_name=provider,
        currency_label="credits",
        collected_at=datetime.now(timezone.utc).isoformat(),
    )


@pytest.mark.asyncio
async def test_dashboard_orders_existing_snapshots_by_configured_provider_order(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    await store.save_many([make_snapshot("mytokk"), make_snapshot("uuapi"), make_snapshot("yundu")])

    service = DashboardService(store, FakeAuthManager())
    rows = await service.dashboard()
    await service.close()

    assert [row["provider"] for row in rows] == ["uuapi", "yundu", "mytokk"]
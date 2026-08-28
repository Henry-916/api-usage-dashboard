from datetime import datetime, timedelta, timezone

import pytest

from app.db import SnapshotStore
from app.models import AccountSnapshot


def _snapshot(provider, collected_at, balance=1.0):
    return AccountSnapshot(
        provider=provider, provider_name=provider, currency_label="￥",
        collected_at=collected_at, balance=balance,
    )


@pytest.mark.asyncio
async def test_latest_returns_newest_by_collected_at_even_if_inserted_out_of_order(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    older = _snapshot("uuapi", "2026-08-27T08:00:00+00:00", balance=10.0)
    newer = _snapshot("uuapi", "2026-08-27T10:00:00+00:00", balance=20.0)
    # Insert older first (higher position), then newer — simulating clock skew/recovery.
    await store.save_many([older])
    await store.save_many([newer])
    rows = await store.latest()
    assert len(rows) == 1
    assert rows[0]["balance"] == 20.0


@pytest.mark.asyncio
async def test_latest_falls_back_to_id_when_collected_at_unparseable(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    bad = AccountSnapshot(provider="yundu", provider_name="yundu", currency_label="￥", collected_at="not-a-date", balance=5.0)
    good = AccountSnapshot(provider="yundu", provider_name="yundu", currency_label="￥", collected_at="2026-08-27T10:00:00+00:00", balance=15.0)
    await store.save_many([bad])
    await store.save_many([good])
    rows = await store.latest()
    assert len(rows) == 1
    # Row with parseable collected_at should win over unparseable with lower id.
    assert rows[0]["balance"] == 15.0


@pytest.mark.asyncio
async def test_latest_uses_highest_id_when_all_timestamps_are_invalid(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    await store.save_many([_snapshot("uuapi", "zzzz", balance=1.0)])
    await store.save_many([_snapshot("uuapi", "aaaa", balance=2.0)])
    rows = await store.latest()
    assert len(rows) == 1
    assert rows[0]["balance"] == 2.0


@pytest.mark.asyncio
async def test_latest_returns_one_row_per_provider(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    await store.save_many([
        _snapshot("uuapi", "2026-08-27T08:00:00+00:00"),
        _snapshot("yundu", "2026-08-27T09:00:00+00:00"),
        _snapshot("mytokk", "2026-08-27T07:00:00+00:00"),
    ])
    rows = await store.latest()
    providers = {row["provider"] for row in rows}
    assert providers == {"uuapi", "yundu", "mytokk"}


@pytest.mark.asyncio
async def test_history_filters_by_hours(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    now = datetime.now(timezone.utc)
    recent = now.isoformat()
    old = (now - timedelta(hours=200)).isoformat()
    await store.save_many([
        AccountSnapshot(provider="uuapi", provider_name="UU", currency_label="￥", collected_at=recent, balance=1.0),
        AccountSnapshot(provider="uuapi", provider_name="UU", currency_label="￥", collected_at=old, balance=2.0),
    ])
    rows = await store.history(hours=168)
    assert len(rows) == 1
    assert rows[0]["balance"] == 1.0

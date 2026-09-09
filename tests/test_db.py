from datetime import datetime, timedelta, timezone
import sqlite3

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
async def test_latest_uses_higher_id_for_equal_timestamps(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    timestamp = "2026-08-27T10:00:00+00:00"
    await store.save_many([
        _snapshot("uuapi", timestamp, balance=10.0),
        _snapshot("uuapi", timestamp, balance=20.0),
    ])
    rows = await store.latest()
    assert rows[0]["balance"] == 20.0


@pytest.mark.asyncio
async def test_latest_orders_equivalent_offsets_by_instant(tmp_path):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    await store.save_many([
        _snapshot("uuapi", "2026-08-27T18:00:00+08:00", balance=10.0),
        _snapshot("uuapi", "2026-08-27T11:00:00+00:00", balance=20.0),
        _snapshot("uuapi", "2026-08-27T12:00:00+00:00", balance=30.0),
    ])
    rows = await store.latest()
    assert rows[0]["balance"] == 30.0


@pytest.mark.asyncio
async def test_init_backfills_old_database_once_without_rebuilding_on_restart(tmp_path, monkeypatch):
    path = tmp_path / "usage.db"
    conn = sqlite3.connect(path)
    conn.execute("""
        CREATE TABLE snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider TEXT NOT NULL,
            provider_name TEXT NOT NULL,
            currency_label TEXT NOT NULL,
            collected_at TEXT NOT NULL,
            balance REAL,
            total_cost REAL,
            today_cost REAL,
            total_actual_cost REAL,
            today_actual_cost REAL,
            total_requests INTEGER,
            today_requests INTEGER,
            total_tokens INTEGER,
            today_tokens INTEGER,
            total_input_tokens INTEGER,
            today_input_tokens INTEGER,
            total_output_tokens INTEGER,
            today_output_tokens INTEGER,
            total_cache_read_tokens INTEGER,
            today_cache_read_tokens INTEGER,
            total_cache_creation_tokens INTEGER,
            today_cache_creation_tokens INTEGER,
            rpm REAL,
            tpm REAL,
            average_duration_ms REAL,
            error TEXT
        )
    """)
    conn.executemany(
        "INSERT INTO snapshots (provider, provider_name, currency_label, collected_at, balance) VALUES (?, ?, ?, ?, ?)",
        [
            ("uuapi", "uuapi", "￥", "2026-08-27T08:00:00+00:00", 10.0),
            ("uuapi", "uuapi", "￥", "2026-08-27T10:00:00+00:00", 20.0),
            ("yundu", "yundu", "￥", "invalid", 30.0),
        ],
    )
    conn.commit()
    conn.close()

    store = SnapshotStore(path)
    await store.init()
    assert {row["provider"]: row["balance"] for row in await store.latest()} == {
        "uuapi": 20.0,
        "yundu": 30.0,
    }

    statements = []
    original_connect = sqlite3.connect

    def traced_connect(*args, **kwargs):
        conn = original_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    await store.init()
    assert not any("FROM snapshots" in statement for statement in statements)
    assert not any("DELETE FROM latest_snapshots" in statement for statement in statements)


@pytest.mark.asyncio
async def test_latest_reads_pointer_table_instead_of_scanning_snapshot_history(tmp_path, monkeypatch):
    store = SnapshotStore(tmp_path / "usage.db")
    await store.init()
    await store.save_many([_snapshot("uuapi", "2026-08-27T10:00:00+00:00")])

    statements = []
    original_connect = sqlite3.connect

    def traced_connect(*args, **kwargs):
        conn = original_connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced_connect)
    await store.latest()
    latest_statement = next(statement for statement in statements if "SELECT snapshots.*" in statement)
    assert "latest_snapshots" in latest_statement
    assert "JOIN snapshots" in latest_statement
    assert "ORDER BY snapshots.provider" in latest_statement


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

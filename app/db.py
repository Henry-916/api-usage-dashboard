from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import AccountSnapshot


SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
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
);
CREATE INDEX IF NOT EXISTS idx_snapshots_provider_time
ON snapshots(provider, collected_at DESC);
"""


class SnapshotStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    async def init(self) -> None:
        await asyncio.to_thread(self._init_sync)

    def _init_sync(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    async def save_many(self, snapshots: list[AccountSnapshot]) -> None:
        await asyncio.to_thread(self._save_many_sync, snapshots)

    def _save_many_sync(self, snapshots: list[AccountSnapshot]) -> None:
        columns = [
            "provider", "provider_name", "currency_label", "collected_at", "balance",
            "total_cost", "today_cost", "total_actual_cost", "today_actual_cost",
            "total_requests", "today_requests", "total_tokens", "today_tokens",
            "total_input_tokens", "today_input_tokens", "total_output_tokens",
            "today_output_tokens", "total_cache_read_tokens", "today_cache_read_tokens",
            "total_cache_creation_tokens", "today_cache_creation_tokens", "rpm", "tpm",
            "average_duration_ms", "error",
        ]
        placeholders = ",".join("?" for _ in columns)
        sql = f"INSERT INTO snapshots ({','.join(columns)}) VALUES ({placeholders})"
        rows = []
        for snapshot in snapshots:
            data = snapshot.to_dict()
            rows.append(tuple(data[col] for col in columns))
        with self._connect() as conn:
            conn.executemany(sql, rows)

    async def latest(self) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._latest_sync)

    @staticmethod
    def _sort_key(row: dict[str, Any]) -> tuple[int, float, int]:
        """Newest snapshot: parseable time first, then later id.

        Unparseable collected_at values rank below any valid timestamp and
        are distinguished by id so the latest insert still wins.
        """
        raw = row.get("collected_at") or ""
        row_id = int(row.get("id") or 0)
        try:
            timestamp = datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return (0, float("-inf"), row_id)
        return (1, timestamp, row_id)

    def _latest_sync(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows: list[dict[str, Any]] = [dict(row) for row in conn.execute(
                "SELECT * FROM snapshots ORDER BY provider, id DESC"
            ).fetchall()]

        latest_by_provider: dict[str, dict[str, Any]] = {}
        for row in rows:
            provider = row["provider"]
            current = latest_by_provider.get(provider)
            if current is None or self._sort_key(row) > self._sort_key(current):
                latest_by_provider[provider] = row

        return list(latest_by_provider.values())

    async def history(self, *, hours: int = 168) -> list[dict[str, Any]]:
        since = datetime.now(timezone.utc) - timedelta(hours=max(1, min(hours, 24 * 90)))
        return await asyncio.to_thread(self._history_sync, since.isoformat())

    def _history_sync(self, since: str) -> list[dict[str, Any]]:
        sql = """
        SELECT provider, provider_name, currency_label, collected_at,
               balance, today_actual_cost, today_cost, total_actual_cost, total_cost,
               total_requests, today_requests, rpm, tpm, error
        FROM snapshots
        WHERE collected_at >= ?
        ORDER BY collected_at ASC
        """
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(sql, (since,)).fetchall()]

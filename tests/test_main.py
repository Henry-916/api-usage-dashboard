import asyncio
from types import SimpleNamespace

import pytest

import app.main as main


class FakeStore:
    async def init(self):
        return None


class FakeAuthManager:
    async def start(self):
        return None

    async def close(self):
        return None


class FakeService:
    def __init__(self, *, fail_first=False):
        self.calls = 0
        self.fail_first = fail_first
        self.refresh_events = []
        self.second_refresh = asyncio.Event()

    async def refresh(self):
        self.calls += 1
        self.refresh_events.append(self.calls)
        if self.fail_first and self.calls == 1:
            raise RuntimeError("startup failed")
        if self.calls == 2:
            self.second_refresh.set()
        return []

    async def close(self):
        return None


async def _run_lifespan_until_second_refresh(monkeypatch, *, fail_first=False):
    interval = 17
    sleep_started = asyncio.Event()
    sleep_gate = asyncio.Event()
    sleep_delays = []

    async def controlled_sleep(delay):
        sleep_delays.append(delay)
        sleep_started.set()
        await sleep_gate.wait()
        sleep_gate.clear()

    service = FakeService(fail_first=fail_first)
    monkeypatch.setattr(main, "COLLECT_INTERVAL_SECONDS", interval)
    monkeypatch.setattr(
        main,
        "asyncio",
        SimpleNamespace(
            sleep=controlled_sleep,
            create_task=asyncio.create_task,
            CancelledError=asyncio.CancelledError,
        ),
    )
    monkeypatch.setattr(main, "store", FakeStore())
    monkeypatch.setattr(main, "auth_manager", FakeAuthManager())
    monkeypatch.setattr(main, "service", service)
    main._collector_state.update(last_attempt_at=None, last_success_at=None, last_error=None)

    async with main.lifespan(main.app):
        await asyncio.wait_for(sleep_started.wait(), timeout=1)
        assert service.calls == 1
        assert sleep_delays == [interval]
        sleep_gate.set()
        await asyncio.wait_for(service.second_refresh.wait(), timeout=1)
        assert service.calls == 2
        assert sleep_delays[:2] == [interval, interval]


@pytest.mark.asyncio
async def test_startup_refresh_is_not_repeated_until_full_interval(monkeypatch):
    await _run_lifespan_until_second_refresh(monkeypatch)


@pytest.mark.asyncio
async def test_failed_startup_refresh_waits_full_interval_before_retry(monkeypatch):
    await _run_lifespan_until_second_refresh(monkeypatch, fail_first=True)
    assert main._collector_state["last_error"] is None

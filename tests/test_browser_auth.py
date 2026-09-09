import asyncio
import inspect
from pathlib import Path

import pytest

import app.browser_auth as browser_auth
from app.browser_auth import BrowserAuthManager, BrowserCredentials, _PlaywrightLoop
from app.config import ProviderConfig


class FakePlaywrightLoop:
    """Deterministic stand-in for the dedicated Playwright thread."""

    def __init__(self):
        self.running = False
        self.start_count = 0
        self.stop_count = 0
        self.call_count = 0

    def start(self):
        self.running = True
        self.start_count += 1

    async def call(self, coro):
        if not self.running:
            coro.close()
            raise RuntimeError("Playwright event loop is not running")
        self.call_count += 1
        return await coro

    def stop(self):
        self.running = False
        self.stop_count += 1


class FakeEventTarget:
    def __init__(self):
        self.handlers = {}

    def on(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def emit(self, event, *args):
        for callback in tuple(self.handlers.get(event, ())):
            result = callback(*args)
            if inspect.isawaitable(result):
                asyncio.create_task(result)


class FakePage(FakeEventTarget):
    def __init__(self):
        super().__init__()
        self.closed = False
        self.url = "about:blank"
        self.goto_count = 0
        self.reload_count = 0
        self.front_count = 0

    def is_closed(self):
        return self.closed

    async def goto(self, url, **_kwargs):
        self.goto_count += 1
        self.url = url
        await asyncio.sleep(0)

    async def reload(self, **_kwargs):
        self.reload_count += 1
        await asyncio.sleep(0)

    async def bring_to_front(self):
        self.front_count += 1

    async def close(self):
        if self.closed:
            return
        self.closed = True
        self.emit("close")


class FakeContext(FakeEventTarget):
    def __init__(self, *, headless=False):
        super().__init__()
        self.headless = headless
        self.closed = False
        self.pages = []

    def is_closed(self):
        return self.closed

    async def new_page(self):
        page = FakePage()
        self.pages.append(page)
        return page

    async def close(self):
        if self.closed:
            return
        self.closed = True
        for page in tuple(self.pages):
            await page.close()
        self.emit("close")


class FakeChromium:
    def __init__(self, contexts):
        self.contexts = contexts

    async def launch_persistent_context(self, *, user_data_dir, headless):
        assert user_data_dir
        context = FakeContext(headless=headless)
        self.contexts.append(context)
        return context


class FakePlaywright:
    def __init__(self, contexts):
        self.chromium = FakeChromium(contexts)
        self.stop_count = 0

    async def stop(self):
        self.stop_count += 1


class FakePlaywrightFactory:
    def __init__(self, contexts):
        self.contexts = contexts
        self.instances = []

    async def start(self):
        instance = FakePlaywright(self.contexts)
        self.instances.append(instance)
        return instance


class FakeRequest:
    def __init__(self, url, headers, *, page=None):
        self.url = url
        self.headers = dict(headers)
        self.page = page
        self.all_headers_calls = 0

    async def all_headers(self):
        self.all_headers_calls += 1
        return dict(self.headers)


PROVIDERS = (
    ProviderConfig(
        slug="uuapi",
        name="UU API",
        base_url="https://uuapi.test/api/v1",
        dashboard_url="https://uuapi.test/dashboard",
        currency_label="￥",
        cost_group="CNY",
    ),
    ProviderConfig(
        slug="yundu",
        name="云渡",
        base_url="https://yundu.test/api/v1",
        dashboard_url="https://yundu.test/dashboard",
        currency_label="￥",
        cost_group="CNY",
    ),
    ProviderConfig(
        slug="mytokk",
        name="MyTokk",
        base_url="https://mytokk.test/api/v1",
        dashboard_url="https://mytokk.test/dashboard",
        currency_label="￥",
        cost_group="CNY",
        requires_device_id=True,
    ),
)


def make_manager(monkeypatch, tmp_path, *, loop=None, **kwargs):
    contexts = []
    factory = FakePlaywrightFactory(contexts)
    monkeypatch.setattr(browser_auth, "async_playwright", lambda: factory)
    manager = BrowserAuthManager(
        PROVIDERS,
        profile_path=Path(tmp_path) / "profile",
        playwright_loop=loop or FakePlaywrightLoop(),
        **kwargs,
    )
    return manager, contexts


async def flush_tasks(rounds=4):
    for _ in range(rounds):
        await asyncio.sleep(0)


async def capture(manager, slug, authorization, *, device_id=None, page=None, generation=None):
    provider = manager.providers[slug]
    headers = {"authorization": authorization}
    if device_id is not None:
        headers["x-device-id"] = device_id
    request = FakeRequest(provider.base_url + "/usage", headers, page=page)
    capture_generation = (
        manager._active_browser_generation if generation is None else generation
    )
    await manager._capture_request(request, capture_generation)
    return request


async def open_auto_page(manager, slug="uuapi"):
    await manager.start()
    await manager._open_provider_on_pw(slug, focus=False, manual=False, auto_open=True)
    return manager._pages[slug]


def test_playwright_driver_starts_from_selector_loop():
    async def start_and_stop_driver():
        playwright = await browser_auth.async_playwright().start()
        await playwright.stop()

    async def body():
        pw_loop = _PlaywrightLoop()
        pw_loop.start()
        try:
            await pw_loop.call(start_and_stop_driver())
        finally:
            pw_loop.stop()

    loop = asyncio.SelectorEventLoop()
    try:
        loop.run_until_complete(body())
    finally:
        loop.close()


@pytest.mark.asyncio
async def test_manager_only_start_defers_playwright_until_explicit_open(monkeypatch, tmp_path):
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=True)
    loop = manager._pw
    try:
        await manager.start(auto_open=False)
        assert manager._started
        assert not loop.running
        assert contexts == []
        assert manager._context is None

        await manager.open_provider("uuapi", focus=False)
        assert loop.running
        assert len(contexts) == 1
        assert manager._context is contexts[0]
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_auto_open_uses_one_max_fifteen_second_deadline_and_opens_all_providers(
    monkeypatch, tmp_path
):
    wait_for_calls = []

    async def timeout_after_tasks(awaitable, timeout):
        wait_for_calls.append(timeout)
        await asyncio.sleep(0)
        raise asyncio.TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", timeout_after_tasks)
    manager, contexts = make_manager(
        monkeypatch,
        tmp_path,
        headless=False,
        auto_open=True,
        auto_open_timeout=90,
    )
    try:
        await manager.start()
        await flush_tasks()
        assert wait_for_calls == [15.0]
        assert len(contexts) == 1
        assert len(contexts[0].pages) == 3
        assert all(not page.closed for page in contexts[0].pages)
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_headless_timed_out_auto_pages_close(monkeypatch, tmp_path):
    async def timeout_after_tasks(awaitable, timeout):
        await asyncio.sleep(0)
        raise asyncio.TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", timeout_after_tasks)
    manager, contexts = make_manager(
        monkeypatch,
        tmp_path,
        headless=True,
        auto_open=True,
        auto_open_timeout=1,
    )
    await manager.start()
    await flush_tasks()
    assert len(contexts[0].pages) == 3
    assert all(page.closed for page in contexts[0].pages)
    await manager.close()


@pytest.mark.asyncio
async def test_mytokk_incomplete_capture_never_overwrites_valid_pair(monkeypatch, tmp_path):
    manager, _ = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    try:
        await capture(manager, "mytokk", "Bearer valid", device_id="device-a")
        original = await manager.get_credentials("mytokk")
        assert original is not None
        assert original.capture_version == 1

        await capture(manager, "mytokk", "Bearer replacement")
        await capture(manager, "mytokk", "Bearer replacement", device_id="")
        await capture(manager, "mytokk", "Basic replacement", device_id="device-b")
        current = await manager.get_credentials("mytokk")
        assert current == original
        assert current.device_id == "device-a"
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_valid_recaptures_increment_version_and_auto_page_closes_after_latest_capture(
    monkeypatch, tmp_path
):
    waiters = []

    async def controlled_sleep(delay):
        assert delay == 2.0
        waiter = asyncio.Event()
        waiters.append(waiter)
        await waiter.wait()

    manager, _ = make_manager(
        monkeypatch,
        tmp_path,
        auto_open=False,
        sleep=controlled_sleep,
    )
    page = await open_auto_page(manager)
    try:
        await capture(manager, "uuapi", "Bearer same", page=page)
        await flush_tasks()
        await capture(manager, "uuapi", "Bearer same", page=page)
        await flush_tasks()
        current = await manager.get_credentials("uuapi")
        assert current is not None
        assert current.capture_version == 2
        assert len(waiters) == 2

        waiters[1].set()
        await flush_tasks()
        assert page.closed
        assert "uuapi" not in manager._pages
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_public_open_promotes_auto_page_and_bypasses_failure_cooldown(monkeypatch, tmp_path):
    manager, _ = make_manager(monkeypatch, tmp_path, auto_open=False)
    page = await open_auto_page(manager)
    try:
        state = manager._page_states["uuapi"]
        manager._recovery_failure_until["uuapi"] = 1000.0
        await manager.open_provider("uuapi", focus=False)
        assert manager._recovery_failure_until.get("uuapi") is None
        assert manager._page_states["uuapi"] is state
        assert state.manual
        assert not state.auto_open

        await capture(manager, "uuapi", "Bearer manual", page=page)
        await flush_tasks()
        assert not page.closed
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_page_and_context_close_clear_stale_references_and_next_open_recreates(
    monkeypatch, tmp_path
):
    loop = FakePlaywrightLoop()
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=False, loop=loop)
    await manager.start()
    try:
        await manager.open_provider("uuapi", focus=False)
        first_page = manager._pages["uuapi"]
        first_page.emit("crash")
        assert "uuapi" not in manager._pages
        assert "uuapi" not in manager._page_states

        await manager.open_provider("uuapi", focus=False)
        second_page = manager._pages["uuapi"]
        assert second_page is not first_page

        contexts[0].emit("close")
        assert manager._context is None
        assert not manager._pages
        await manager.open_provider("uuapi", focus=False)
        assert len(contexts) == 2
        assert manager._pages["uuapi"] is not second_page
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_idle_release_keeps_credentials_and_full_close_is_idempotent(monkeypatch, tmp_path):
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    loop = manager._pw
    assert not loop.running
    await manager.open_provider("uuapi", focus=False)
    assert loop.running
    original_context = contexts[0]
    await capture(manager, "uuapi", "Bearer retained")
    retained = await manager.get_credentials("uuapi")
    assert retained is not None

    await manager.release_idle()
    assert manager._pw.running
    assert manager._pw is loop
    assert original_context.closed
    assert manager._context is None
    assert await manager.get_credentials("uuapi") == retained

    await manager.open_provider("uuapi", focus=False)
    assert manager._pw.running
    assert len(contexts) == 2
    assert contexts[1] is not original_context
    await manager.close()
    await manager.close()
    assert not manager._pw.running
    assert manager._context is None
    assert await manager.get_credentials("uuapi") == retained


@pytest.mark.asyncio
async def test_stale_browser_generation_cannot_overwrite_new_credentials(monkeypatch, tmp_path):
    manager, _ = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    try:
        await manager.open_provider("uuapi", focus=False)
        generation = manager._active_browser_generation
        await capture(manager, "uuapi", "Bearer current", generation=generation)
        manager._active_browser_generation = (generation or 0) + 1
        await capture(manager, "uuapi", "Bearer stale", generation=generation)
        current = await manager.get_credentials("uuapi")
        assert current is not None
        assert current.authorization == "Bearer current"
        assert current.capture_version == 1
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_close_barrier_blocks_queued_manual_open(monkeypatch, tmp_path):
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    await manager._lifecycle_lock.acquire()
    try:
        open_task = asyncio.create_task(manager.open_provider("uuapi", focus=False))
        await asyncio.sleep(0)
        close_task = asyncio.create_task(manager.close())
        await asyncio.sleep(0)
        assert manager._closing

        manager._lifecycle_lock.release()
        await asyncio.gather(open_task, close_task)
        assert manager._closed
        assert contexts == []
        assert not manager._pw.running
    finally:
        if manager._lifecycle_lock.locked():
            manager._lifecycle_lock.release()
        await manager.close()


@pytest.mark.asyncio
async def test_open_after_full_close_recreates_manager_browser_and_page(monkeypatch, tmp_path):
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    await manager.close()
    assert manager._closed
    assert not manager._pw.running

    await manager.open_provider("uuapi", focus=False)

    assert manager._started
    assert not manager._closed
    assert manager._pw.running
    assert len(contexts) == 1
    assert manager._context is contexts[0]
    assert "uuapi" in manager._pages
    await manager.close()


@pytest.mark.asyncio
async def test_close_barrier_rejects_new_recovery_without_starting_browser(monkeypatch, tmp_path):
    manager, contexts = make_manager(monkeypatch, tmp_path, auto_open=False)
    await manager.start()
    await manager._lifecycle_lock.acquire()
    try:
        close_task = asyncio.create_task(manager.close())
        await asyncio.sleep(0)
        assert manager._closing

        result = await manager.refresh_credentials("uuapi", "Bearer stale")
        assert result is None
        assert manager._recovery_tasks == {}
        assert contexts == []

        manager._lifecycle_lock.release()
        await close_task
        assert manager._closed
        assert not manager._pw.running
    finally:
        if manager._lifecycle_lock.locked():
            manager._lifecycle_lock.release()
        await manager.close()


@pytest.mark.asyncio
async def test_concurrent_recovery_requests_share_one_task_and_accept_same_token_recapture(
    monkeypatch, tmp_path
):
    manager, _ = make_manager(monkeypatch, tmp_path, auto_open=False, capture_timeout=1)
    await manager.start()
    await manager.open_provider("uuapi", focus=False)
    page = manager._pages["uuapi"]
    await capture(manager, "uuapi", "Bearer same", page=page)
    try:
        first = asyncio.create_task(manager.refresh_credentials("uuapi", "Bearer same"))
        second = asyncio.create_task(manager.refresh_credentials("uuapi", "Bearer same"))
        for _ in range(6):
            await asyncio.sleep(0)
        assert page.reload_count == 1
        await capture(manager, "uuapi", "Bearer same", page=page)
        first_result, second_result = await asyncio.gather(first, second)
        assert first_result is not None
        assert first_result is second_result
        assert first_result.capture_version == 2
        assert page.reload_count == 1
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_recovery_failure_has_monotonic_cooldown_and_manual_open_bypasses_it(
    monkeypatch, tmp_path
):
    now = [0.0]
    manager, _ = make_manager(
        monkeypatch,
        tmp_path,
        auto_open=False,
        capture_timeout=0,
        clock=lambda: now[0],
    )
    await manager.start()
    await manager.open_provider("uuapi", focus=False)
    page = manager._pages["uuapi"]
    await capture(manager, "uuapi", "Bearer old", page=page)
    try:
        assert await manager.refresh_credentials("uuapi", "Bearer old") is None
        assert page.reload_count == 1
        assert await manager.refresh_credentials("uuapi", "Bearer old") is None
        assert page.reload_count == 1

        await manager.open_provider("uuapi", focus=False)
        now[0] = 1.0
        assert await manager.refresh_credentials("uuapi", "Bearer old") is None
        assert page.reload_count == 2

        now[0] = 61.0
        assert await manager.refresh_credentials("uuapi", "Bearer old") is None
        assert page.reload_count == 3
    finally:
        await manager.close()


@pytest.mark.asyncio
async def test_headless_failed_recovery_cleans_auto_browser_but_preserves_manual_page(
    monkeypatch, tmp_path
):
    now = [100.0]
    playwright_loop = _PlaywrightLoop()
    manager, contexts = make_manager(
        monkeypatch,
        tmp_path,
        headless=True,
        auto_open=False,
        capture_timeout=0,
        clock=lambda: now[0],
        loop=playwright_loop,
    )
    await manager.start()
    try:
        host_loop = asyncio.get_running_loop()
        callback_loops = []
        idle_check = manager._browser_is_idle_for_release

        async def observed_idle_check(*, other_recoveries):
            callback_loops.append(asyncio.get_running_loop())
            return await idle_check(other_recoveries=other_recoveries)

        monkeypatch.setattr(manager, "_browser_is_idle_for_release", observed_idle_check)

        await manager._open_provider_on_pw(
            "uuapi",
            focus=False,
            manual=False,
            auto_open=False,
        )
        auto_page = manager._pages["uuapi"]
        await capture(manager, "uuapi", "Bearer retained", page=auto_page)
        retained = await manager.get_credentials("uuapi")

        assert await manager.refresh_credentials("uuapi", "Bearer retained") is None
        assert auto_page.closed
        assert manager._pages == {}
        assert manager._page_states == {}
        assert manager._context is None
        assert manager._playwright is None
        assert contexts[0].closed
        assert manager._pw.running
        assert await manager.get_credentials("uuapi") == retained
        assert manager._recovery_failure_until["uuapi"] == 160.0
        assert manager._recovery_tasks == {}
        assert not manager._recovery_active
        assert callback_loops == [playwright_loop._loop]
        assert callback_loops[0] is not host_loop

        await manager.open_provider("yundu", focus=False)
        manual_page = manager._pages["yundu"]
        await capture(manager, "yundu", "Bearer manual", page=manual_page)

        assert await manager.refresh_credentials("yundu", "Bearer manual") is None
        assert not manual_page.closed
        assert manager._pages["yundu"] is manual_page
        assert manager._context is contexts[1]
        assert manager._pw.running
        assert await manager.get_credentials("yundu") is not None
        assert manager._recovery_failure_until["yundu"] == 160.0
    finally:
        await manager.close()

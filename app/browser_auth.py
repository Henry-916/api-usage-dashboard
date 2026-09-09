from __future__ import annotations

import asyncio
import inspect
import sys
import threading
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, TypeVar

from playwright.async_api import BrowserContext, Page, Request, async_playwright

from .config import ProviderConfig

T = TypeVar("T")


class _PlaywrightLoop:
    """Run Playwright on a subprocess-capable loop.

    Windows + uvicorn --reload uses SelectorEventLoop, which cannot spawn the
    Playwright driver. Keep Playwright off the ASGI loop.  The object is kept
    deliberately small so tests can replace it with a deterministic fake.
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()

    @property
    def running(self) -> bool:
        return self._loop is not None and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._ready.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="playwright-loop",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(timeout=10):
            raise RuntimeError("failed to start Playwright event loop")

    def _run(self) -> None:
        loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            with suppress(Exception):
                loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def call(self, coro: Coroutine[Any, Any, T]) -> T:
        loop = self._loop
        if loop is None:
            # Do not leave a submitted coroutine unclosed when callers race a
            # stop with a new operation.
            with suppress(Exception):
                coro.close()
            raise RuntimeError("Playwright event loop is not running")
        return await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, loop))

    def stop(self) -> None:
        loop = self._loop
        thread = self._thread
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=10)
        self._loop = None
        self._thread = None
        self._ready.clear()


@dataclass(slots=True)
class BrowserCredentials:
    authorization: str
    device_id: str | None = None
    captured_at: str | None = None
    # A token can be captured more than once.  Consumers historically only
    # used the first three fields; the version is an additive, internal-safe
    # way to distinguish a fresh capture from an unchanged token.
    capture_version: int = 0


class CredentialSource(Protocol):
    async def get_credentials(self, provider_slug: str) -> BrowserCredentials | None:
        ...

    async def refresh_credentials(
        self, provider_slug: str, stale_authorization: str | None = None
    ) -> BrowserCredentials | None:
        ...


@dataclass(slots=True)
class _PageState:
    slug: str
    page: Page
    generation: int
    manual: bool
    auto_open: bool
    capture_version_at_open: int
    idle_task: asyncio.Task[Any] | None = None


class BrowserAuthManager:
    """Capture dashboard auth headers from a persistent local browser session.

    Manager state (credentials, recovery coordination, and lifecycle) lives on
    the caller's asyncio loop.  Every Playwright object and every Playwright
    method call lives on ``_PlaywrightLoop``.  This separation is important on
    Windows, where the ASGI loop used by uvicorn's reload process cannot spawn
    the Playwright driver.

    Sensitive header values stay in process memory only. The persistent browser
    profile is stored under data/ (gitignored) so website login sessions survive
    application restarts without copying tokens into .env files.
    """

    def __init__(
        self,
        providers: tuple[ProviderConfig, ...],
        *,
        profile_path: Path,
        headless: bool = False,
        auto_open: bool = True,
        clock: Callable[[], float] | None = None,
        auto_open_timeout: float = 15.0,
        capture_timeout: float = 5.0,
        capture_close_delay: float = 2.0,
        recovery_failure_cooldown: float = 60.0,
        sleep: Callable[[float], Awaitable[Any]] | None = None,
        playwright_loop: _PlaywrightLoop | None = None,
    ) -> None:
        self.providers = {provider.slug: provider for provider in providers}
        self.profile_path = profile_path
        self.headless = headless
        self.auto_open = auto_open

        # The manager lifecycle is intentionally distinct from the browser
        # lifecycle. release_idle() closes the browser resources on the
        # retained Playwright loop; full close() also stops that loop.
        self._started = False
        self._auto_open_done = False
        self._host_loop: asyncio.AbstractEventLoop | None = None
        self._lifecycle_lock = asyncio.Lock()
        # Keep the old name as an alias for callers/tests that used this
        # private lock while preserving the public API.
        self._start_lock = self._lifecycle_lock

        self._playwright = None
        self._context: BrowserContext | None = None
        self._pages: dict[str, Page] = {}
        self._page_states: dict[str, _PageState] = {}
        self._auto_open_tasks: set[asyncio.Task[Any]] = set()
        self._auto_open_batch_active = False
        self._idle_release_task: asyncio.Task[Any] | None = None

        self._credentials: dict[str, BrowserCredentials] = {}
        self._capture_versions: dict[str, int] = {slug: 0 for slug in self.providers}
        self._credentials_lock = threading.Lock()
        # Events are created on the manager/host loop, never on the Playwright
        # thread.  A None entry simply means no recovery is currently waiting.
        self._credential_events: dict[str, asyncio.Event | None] = {
            slug: None for slug in self.providers
        }

        # Kept for compatibility with the former implementation. Recovery is
        # coordinated by one shared task per provider below.
        self._refresh_locks: dict[str, asyncio.Lock] = {
            slug: asyncio.Lock() for slug in self.providers
        }
        self._recovery_tasks: dict[str, asyncio.Task[BrowserCredentials | None]] = {}
        self._recovery_failure_until: dict[str, float] = {}
        self._recovery_active: set[str] = set()
        self._recovery_state_lock = threading.Lock()

        self._pw = playwright_loop or _PlaywrightLoop()
        self._browser_generation = 0
        self._active_browser_generation: int | None = None
        self._browser_closing = False
        self._closing = False
        self._closed = False
        self._close_task: asyncio.Task[Any] | None = None
        self._lifecycle_generation = 0

        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._auto_open_timeout = min(15.0, max(0.0, float(auto_open_timeout)))
        self._capture_timeout = max(0.0, float(capture_timeout))
        self._capture_close_delay = max(0.0, float(capture_close_delay))
        self._recovery_failure_cooldown = max(0.0, float(recovery_failure_cooldown))

    @property
    def _refresh_tasks(self) -> dict[str, asyncio.Task[BrowserCredentials | None]]:
        """Compatibility alias for the per-provider shared recovery tasks."""

        return self._recovery_tasks

    @property
    def _pages_by_provider(self) -> dict[str, Page]:
        """Compatibility view used by older integrations and focused tests."""

        return self._pages

    # ------------------------------------------------------------------
    # Manager and browser lifecycle
    # ------------------------------------------------------------------

    async def start(self, *, auto_open: bool | None = None) -> None:
        # A start requested while full shutdown is in progress is not allowed
        # to reopen the browser behind close(). A later explicit start, after
        # close() has completed, resets the manager and may initialize it.
        if self._closing and not self._closed:
            return
        async with self._lifecycle_lock:
            if self._closing and not self._closed:
                return
            await self._start_locked(auto_open=auto_open)

    async def _start_locked(self, *, auto_open: bool | None = None) -> None:
        if self._closed:
            self._closed = False
            self._closing = False
            self._close_task = None
            self._auto_open_done = False

        if self._host_loop is None:
            self._host_loop = asyncio.get_running_loop()
        self.profile_path.mkdir(parents=True, exist_ok=True)
        self._started = True

        if auto_open is None:
            auto_open = self.auto_open
        if not auto_open or self._auto_open_done:
            return

        # Mark this before awaiting so a timeout or an individual navigation
        # failure does not cause a later start() to open another set of pages.
        await self._ensure_browser_locked()
        if self._closing or self._closed:
            return
        self._auto_open_done = True
        await self._auto_open_all()

    async def _ensure_browser_locked(self) -> None:
        if self._closing:
            return
        if self._host_loop is None:
            self._host_loop = asyncio.get_running_loop()
        self.profile_path.mkdir(parents=True, exist_ok=True)

        if not self._pw.running:
            self._pw.start()

        try:
            ready = False
            with suppress(Exception):
                ready = await self._pw.call(self._browser_ready())
            if not ready:
                await self._pw.call(self._start_browser())
            self._started = True
        except BaseException:
            with suppress(Exception):
                if self._pw.running:
                    await self._pw.call(self._close_browser())
            self._pw.stop()
            self._clear_browser_references()
            self._started = False
            raise

    async def _browser_ready(self) -> bool:
        context = self._context
        if context is None:
            return False
        try:
            result = await self._resolve_maybe_awaited(context.is_closed())
            return not bool(result)
        except Exception:
            return False

    async def _auto_open_all(self) -> None:
        self._auto_open_batch_active = True
        for slug in self.providers:
            event = self._event_for_current_loop(slug)
            event.clear()
        tasks = [
            asyncio.create_task(
                self._auto_open_provider(
                    slug,
                ),
                name=f"browser-auto-open-{slug}",
            )
            for slug in self.providers
        ]
        if not tasks:
            self._auto_open_batch_active = False
            return
        self._auto_open_tasks.update(tasks)
        for task in tasks:
            task.add_done_callback(self._forget_auto_open_task)

        gathered = asyncio.gather(*tasks, return_exceptions=True)
        try:
            # This is one timeout around the whole fan-out, not one timeout
            # per provider.
            await asyncio.wait_for(asyncio.shield(gathered), timeout=self._auto_open_timeout)
        except asyncio.TimeoutError:
            if self.headless:
                # A headless timed-out batch has no user who can finish a
                # navigation. Cancel the host-side wait first, let any
                # in-flight PW calls settle, then close every auto page that
                # made it into the context. The second close pass handles a
                # page created at the timeout boundary.
                gathered.cancel()
                with suppress(BaseException):
                    await gathered
                self._auto_open_batch_active = False
                if self._pw.running:
                    with suppress(Exception):
                        await self._pw.call(self._close_timed_out_auto_pages())
                if self._pw.running:
                    with suppress(Exception):
                        await self._pw.call(self._schedule_idle_release_on_pw())
            else:
                # Headed timed-out auto pages are intentionally left visible
                # for the user to complete. The provider tasks remain in the
                # PW loop; their return values are consumed by the gather
                # callback once navigation eventually settles.
                self._auto_open_batch_active = False
                gathered.add_done_callback(self._consume_auto_open_result)
                gathered.add_done_callback(self._auto_open_batch_done)
                if self._pw.running:
                    with suppress(Exception):
                        await self._pw.call(self._schedule_idle_release_on_pw())
        except asyncio.CancelledError:
            gathered.cancel()
            with suppress(BaseException):
                await gathered
            self._auto_open_batch_active = False
            raise
        else:
            self._auto_open_batch_active = False
            if self._pw.running:
                with suppress(Exception):
                    await self._pw.call(self._schedule_idle_release_on_pw())

    async def _auto_open_provider(self, provider_slug: str) -> None:
        if self._closing or self._closed:
            return
        try:
            await self._open_provider_on_pw(
                provider_slug,
                reload=False,
                focus=False,
                manual=False,
                auto_open=True,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            # One provider's navigation failure must not prevent the other
            # providers from opening or make the shared deadline fail loudly.
            return

        with self._credentials_lock:
            ready = self._credentials.get(provider_slug) is not None
        if ready:
            with suppress(Exception):
                await self._pw.call(self._schedule_auto_close_for_provider(provider_slug))
            return
        event = self._credential_events.get(provider_slug)
        if event is not None:
            await event.wait()

    async def close(self) -> None:
        """Fully close browser resources; safe to call repeatedly."""

        current_task = asyncio.current_task()
        if self._closed:
            return
        if self._closing:
            close_task = self._close_task
            if close_task is not None and close_task is not current_task:
                with suppress(BaseException):
                    await asyncio.shield(close_task)
            return

        # Set the admission barrier before any await. Work that is queued
        # behind the lifecycle lock must observe this and become a no-op rather
        # than recreating a browser after shutdown has started.
        self._closing = True
        self._close_task = current_task
        self._lifecycle_generation += 1
        await self._cancel_idle_release()
        await self._wait_for_recoveries()
        try:
            async with self._lifecycle_lock:
                await self._cancel_auto_open_tasks()
                # Holding the lifecycle lock means an in-flight recovery owns
                # the browser until its capture wait finishes. In particular,
                # close cannot invalidate a recovery's page halfway through a
                # refresh.
                if self._pw.running:
                    with suppress(Exception):
                        await self._pw.call(self._close_browser())
                    self._pw.stop()
                else:
                    # A fake or a failed startup may still have in-memory
                    # browser references even though its loop has stopped.
                    self._clear_browser_references()

                self._started = False
                self._auto_open_done = False
                self._host_loop = None
                with self._recovery_state_lock:
                    self._recovery_active.clear()
                self._closed = True
                self._closing = False
        except BaseException:
            self._closing = False
            raise
        finally:
            self._close_task = None

    async def release_idle(self) -> None:
        """Release browser/context/driver resources without forgetting auth.

        The manager and dedicated loop remain started so the next explicit open
        can create a fresh Playwright driver/context on that same loop.
        Credentials and capture versions deliberately survive this operation.
        """

        if self._closing or self._closed:
            return
        if asyncio.current_task() is not self._idle_release_task:
            await self._cancel_idle_release()
        await self._wait_for_recoveries()
        async with self._lifecycle_lock:
            await self._cancel_auto_open_tasks()
            if self._pw.running:
                with suppress(Exception):
                    await self._pw.call(self._close_browser())
            else:
                self._clear_browser_references()

    async def _close(self) -> None:
        await self.close()

    async def idle_release(self) -> None:
        """Compatibility alias for callers that use noun-first wording."""

        await self.release_idle()

    async def _release_idle(self) -> None:
        await self.release_idle()

    async def _wait_for_recoveries(self) -> None:
        current = asyncio.current_task()
        while True:
            tasks = [
                task
                for task in self._recovery_tasks.values()
                if not task.done() and task is not current
            ]
            if not tasks:
                return
            await asyncio.gather(*(asyncio.shield(task) for task in tasks), return_exceptions=True)

    def _forget_auto_open_task(self, task: asyncio.Task[Any]) -> None:
        self._auto_open_tasks.discard(task)

    def _auto_open_batch_done(self, _: asyncio.Future[Any]) -> None:
        self._auto_open_batch_active = False
        task = asyncio.create_task(self._finish_auto_open_batch(), name="browser-auto-open-finished")
        task.add_done_callback(self._consume_auto_open_result)

    async def _finish_auto_open_batch(self) -> None:
        if self._pw.running:
            with suppress(Exception):
                await self._pw.call(self._schedule_idle_release_on_pw())

    def _cancel_idle_release_task(self) -> None:
        task = self._idle_release_task
        if task is None or task is asyncio.current_task():
            return
        self._idle_release_task = None
        task.cancel()

    async def _cancel_idle_release(self) -> None:
        task = self._idle_release_task
        if task is None or task is asyncio.current_task():
            return
        with suppress(BaseException):
            # Let a concurrently scheduled idle release finish its cleanup
            # under the lifecycle lock before a full close stops the loop.
            await asyncio.shield(task)
        if task.done() and self._idle_release_task is task:
            self._idle_release_task = None

    @staticmethod
    def _consume_auto_open_result(task: asyncio.Future[Any]) -> None:
        with suppress(BaseException):
            task.result()

    async def _cancel_auto_open_tasks(self) -> None:
        tasks = [task for task in self._auto_open_tasks if not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _schedule_idle_release_on_pw(self) -> None:
        self._maybe_schedule_idle_release()

    def _maybe_schedule_idle_release(self) -> None:
        """Run on the Playwright loop; schedule host-side idle release."""

        if (
            self._browser_closing
            or self._closing
            or self._closed
            or self._auto_open_batch_active
            or self._page_states
            or any(not task.done() for task in self._auto_open_tasks)
            or any(self._is_recovery_active(slug) for slug in self.providers)
        ):
            return
        host = self._host_loop
        if host is None or not host.is_running():
            return
        existing = self._idle_release_task
        if existing is not None and not existing.done():
            return
        lifecycle_generation = self._lifecycle_generation

        def submit() -> None:
            if (
                lifecycle_generation != self._lifecycle_generation
                or self._closing
                or self._closed
            ):
                return
            task = asyncio.create_task(self._release_when_idle(), name="browser-idle-release")
            self._idle_release_task = task
            task.add_done_callback(self._idle_release_done)

        host.call_soon_threadsafe(submit)

    async def _release_when_idle(self) -> None:
        await self.release_idle()

    def _idle_release_done(self, task: asyncio.Task[Any]) -> None:
        if self._idle_release_task is task:
            self._idle_release_task = None
        self._consume_auto_open_result(task)

    async def _start_browser(self) -> None:
        # This coroutine is called only through _PlaywrightLoop.call().
        if self._context is not None:
            with suppress(Exception):
                if not await self._resolve_maybe_awaited(self._context.is_closed()):
                    return
            self._context = None
            self._clear_page_references()
        elif self._page_states:
            self._clear_page_references()

        if self._playwright is None:
            self._playwright = await async_playwright().start()

        generation = self._browser_generation + 1
        self._browser_generation = generation
        self._active_browser_generation = generation
        self._browser_closing = False
        try:
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_path),
                headless=self.headless,
            )
            self._bind_event(
                self._context,
                "request",
                lambda request, generation=generation: self._on_request(request, generation),
            )
            context = self._context
            self._bind_event(
                context,
                "close",
                lambda *_args, context=context, generation=generation: self._on_context_closed(
                    context, generation
                ),
            )
        except BaseException:
            self._active_browser_generation = None
            raise

    @staticmethod
    async def _resolve_maybe_awaited(value: Any) -> Any:
        if inspect.isawaitable(value):
            return await value
        return value

    async def _close_browser(self) -> None:
        # This coroutine is called only through _PlaywrightLoop.call().
        self._browser_closing = True
        self._active_browser_generation = None
        self._cancel_all_idle_tasks()
        self._pages.clear()
        self._page_states.clear()

        context = self._context
        self._context = None
        if context is not None:
            with suppress(Exception):
                await context.close()

        playwright = self._playwright
        self._playwright = None
        if playwright is not None:
            with suppress(Exception):
                await playwright.stop()
        self._browser_closing = False

    def _clear_browser_references(self) -> None:
        self._context = None
        self._playwright = None
        self._active_browser_generation = None
        self._clear_page_references()

    def _clear_page_references(self) -> None:
        self._pages.clear()
        for state in tuple(self._page_states.values()):
            self._cancel_idle_task(state)
        self._page_states.clear()

    async def _recover_browser_open(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
        manual: bool = False,
        auto_open: bool = False,
    ) -> None:
        """Retry an open after a driver/context crash."""

        if self._closing or self._closed:
            return
        await self._ensure_browser_locked()
        if self._closing or self._closed:
            return
        await self._pw.call(
            self._open_provider(
                provider_slug,
                reload=reload,
                focus=focus,
                manual=manual,
                auto_open=auto_open,
            )
        )

    # ------------------------------------------------------------------
    # Browser pages and Playwright event callbacks
    # ------------------------------------------------------------------

    async def open_provider(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
    ) -> None:
        """Open a provider page as a user-controlled/manual page.

        Public opens promote an existing automatic page, cancel its idle close,
        and clear that provider's recovery cooldown.
        """

        self._require_provider(provider_slug)
        if self._closing:
            return
        await self._cancel_idle_release()
        if self._closing:
            return
        if self._closed or not self._started:
            await self.start(auto_open=False)

        async with self._lifecycle_lock:
            if self._closing or self._closed:
                return
            await self._ensure_browser_locked()
            self._recovery_failure_until.pop(provider_slug, None)
            await self._open_provider_on_pw(
                provider_slug,
                reload=reload,
                focus=focus,
                manual=True,
                auto_open=False,
            )

    async def _open_provider_on_pw(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
        manual: bool = False,
        auto_open: bool = False,
    ) -> None:
        if self._closing or self._closed:
            return
        try:
            await self._pw.call(
                self._open_provider(
                    provider_slug,
                    reload=reload,
                    focus=focus,
                    manual=manual,
                    auto_open=auto_open,
                )
            )
        except RuntimeError as exc:
            if str(exc) not in {
                "Playwright event loop is not running",
                "browser context is not running",
                "browser generation is not active",
            }:
                raise
            await self._recover_browser_open(
                provider_slug,
                reload=reload,
                focus=focus,
                manual=manual,
                auto_open=auto_open,
            )

    async def _open_provider(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
        manual: bool = False,
        auto_open: bool = False,
    ) -> None:
        """Open/reload a page.  This coroutine always runs on the PW loop."""

        if self._closing or self._closed:
            return
        provider = self._require_provider(provider_slug)
        context = self._context
        if context is None:
            raise RuntimeError("browser context is not running")

        page = self._pages.get(provider_slug)
        state = self._page_states.get(provider_slug)
        if page is not None and await self._page_is_closed(page):
            self._discard_page_reference(provider_slug, page, state)
            page = None
            state = None

        if page is None:
            if self._closing or self._closed:
                return
            page = await context.new_page()
            if self._closing or self._closed:
                with suppress(Exception):
                    await page.close()
                return
            generation = self._active_browser_generation
            if generation is None:
                raise RuntimeError("browser generation is not active")
            with self._credentials_lock:
                capture_version = self._capture_versions[provider_slug]
            state = _PageState(
                slug=provider_slug,
                page=page,
                generation=generation,
                manual=manual,
                auto_open=auto_open,
                capture_version_at_open=capture_version,
            )
            self._pages[provider_slug] = page
            self._page_states[provider_slug] = state
            self._bind_event(
                page,
                "close",
                lambda *_args, slug=provider_slug, page=page, generation=generation: self._on_page_closed(
                    slug, page, generation
                ),
            )
            self._bind_event(
                page,
                "crash",
                lambda *_args, slug=provider_slug, page=page, generation=generation: self._on_page_closed(
                    slug, page, generation
                ),
            )
            await page.goto(provider.dashboard_url, wait_until="domcontentloaded")
        else:
            assert state is not None
            if manual:
                self._promote_page_manual(state)
            if reload:
                await page.reload(wait_until="domcontentloaded")
            else:
                current = (page.url or "").rstrip("/")
                target_origin = provider.dashboard_url.split("/dashboard", 1)[0]
                if not current.startswith(target_origin):
                    await page.goto(provider.dashboard_url, wait_until="domcontentloaded")

        if state is not None and manual:
            self._promote_page_manual(state)
        if focus:
            await page.bring_to_front()

    async def _maybe_open_provider(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
    ) -> None:
        """Compatibility helper for older internal callers."""

        await self._open_provider_on_pw(
            provider_slug,
            reload=reload,
            focus=focus,
            manual=False,
            auto_open=False,
        )

    async def _page_is_closed(self, page: Page) -> bool:
        try:
            result = await self._resolve_maybe_awaited(page.is_closed())
            return bool(result)
        except Exception:
            # A detached/crashed page is stale even when Playwright cannot
            # answer is_closed() anymore.
            return True

    def _promote_page_manual(self, state: _PageState) -> None:
        state.manual = True
        state.auto_open = False
        self._cancel_idle_task(state)

    def _bind_event(self, target: Any, event: str, callback: Callable[..., Any]) -> None:
        with suppress(Exception):
            target.on(event, callback)

    def _on_context_closed(self, context: Any, generation: int) -> None:
        # Event callbacks run on the PW loop.  Ignore callbacks from a context
        # that has already been replaced or intentionally closed.
        if context is not self._context or generation != self._active_browser_generation:
            return
        self._active_browser_generation = None
        self._context = None
        self._clear_page_references()
        self._maybe_schedule_idle_release()

    def _on_page_closed(self, provider_slug: str, page: Page, generation: int) -> None:
        state = self._page_states.get(provider_slug)
        if state is None or state.page is not page or state.generation != generation:
            return
        self._discard_page_reference(provider_slug, page, state)
        self._signal_provider_event(provider_slug)
        self._maybe_schedule_idle_release()

    def _signal_provider_event(self, provider_slug: str) -> None:
        host = self._host_loop
        event = self._credential_events.get(provider_slug)
        if host is not None and host.is_running() and event is not None:
            host.call_soon_threadsafe(event.set)

    def _discard_page_reference(
        self, provider_slug: str, page: Page | None, state: _PageState | None
    ) -> None:
        current = self._page_states.get(provider_slug)
        if current is not None and (state is None or current is state):
            self._cancel_idle_task(current)
            self._page_states.pop(provider_slug, None)
        if self._pages.get(provider_slug) is page or page is None:
            self._pages.pop(provider_slug, None)

    def _cancel_idle_task(self, state: _PageState) -> None:
        task = state.idle_task
        state.idle_task = None
        if task is None or task is asyncio.current_task():
            return
        task.cancel()

    def _cancel_all_idle_tasks(self) -> None:
        for state in tuple(self._page_states.values()):
            self._cancel_idle_task(state)

    async def _close_page(self, provider_slug: str, state: _PageState) -> None:
        current = self._page_states.get(provider_slug)
        if current is not state:
            return
        self._discard_page_reference(provider_slug, state.page, state)
        with suppress(Exception):
            await state.page.close()
        self._maybe_schedule_idle_release()

    async def _close_timed_out_auto_pages(self) -> None:
        # This coroutine runs on the PW loop after the one shared auto-open
        # deadline expires. Headless sessions must not leave login windows
        # behind, but a page which already captured credentials gets its normal
        # two-second post-capture close instead.
        for provider_slug, state in tuple(self._page_states.items()):
            if state.manual or not state.auto_open:
                continue
            # Headless auto-open has no user-facing window.  Even a page which
            # captured a token just before the shared deadline is closed here;
            # the normal two-second idle close remains the path for successful
            # non-timeout captures.
            await self._close_page(provider_slug, state)

    # ------------------------------------------------------------------
    # Credential capture and storage
    # ------------------------------------------------------------------

    def _on_request(self, request: Request, generation: int | None = None) -> None:
        # Playwright invokes this callback on the dedicated loop.  The
        # generation argument is captured when the context is created, so a
        # late callback from a closed context cannot replace fresh credentials.
        active_generation = self._active_browser_generation
        if generation is not None and generation != active_generation:
            return
        if active_generation is None and generation is not None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._capture_request(request, generation))

    def _on_context_request(self, request: Request, generation: int) -> None:
        """Compatibility callback retaining the context-bound generation."""

        self._on_request(request, generation)

    async def _capture_request(
        self, request: Request, generation: int | None = None
    ) -> None:
        if generation is not None and generation != self._active_browser_generation:
            return
        provider = self._provider_for_url(request.url)
        if provider is None:
            return
        try:
            headers = await request.all_headers()
        except Exception:
            headers = request.headers
        if generation is not None and generation != self._active_browser_generation:
            return

        authorization = self._header_value(headers, "authorization")
        authorization = self._valid_bearer(authorization)
        if authorization is None:
            return

        raw_device_id = self._header_value(headers, "x-device-id")
        device_id = raw_device_id.strip() if isinstance(raw_device_id, str) else None
        if provider.requires_device_id and not device_id:
            # A MyTokk bearer without its matching device id is not a usable
            # credential and must never overwrite a previously valid pair.
            return

        with self._credentials_lock:
            version = self._capture_versions[provider.slug] + 1
            self._capture_versions[provider.slug] = version
            credentials = BrowserCredentials(
                authorization=authorization,
                device_id=device_id,
                captured_at=datetime.now(timezone.utc).isoformat(),
                capture_version=version,
            )
            self._credentials[provider.slug] = credentials

        host = self._host_loop
        event = self._credential_events.get(provider.slug)
        if host is not None and host.is_running() and event is not None:
            host.call_soon_threadsafe(event.set)

        page = self._request_page(request)
        state = self._page_states.get(provider.slug)
        if state is not None and (page is None or state.page is page):
            if not state.manual:
                self._schedule_auto_close(state, version)

    async def _capture(self, request: Request, generation: int | None = None) -> None:
        """Compatibility alias for the request-capture coroutine."""

        await self._capture_request(request, generation)

    @staticmethod
    def _header_value(headers: Mapping[str, Any], name: str) -> str | None:
        wanted = name.lower()
        for key, value in headers.items():
            if str(key).lower() == wanted:
                return value if isinstance(value, str) else str(value)
        return None

    @staticmethod
    def _valid_bearer(value: str | None) -> str | None:
        if not isinstance(value, str):
            return None
        candidate = value.strip()
        if not candidate.lower().startswith("bearer "):
            return None
        if not candidate[7:].strip():
            return None
        return candidate

    @staticmethod
    def _request_page(request: Request) -> Page | None:
        with suppress(Exception):
            page = getattr(request, "page", None)
            if page is not None:
                return page
        with suppress(Exception):
            frame = getattr(request, "frame", None)
            if frame is not None:
                return frame.page
        return None

    def _schedule_auto_close(self, state: _PageState, capture_version: int) -> None:
        self._cancel_idle_task(state)
        state.idle_task = asyncio.create_task(
            self._auto_close_after_capture(state.slug, state, capture_version),
            name=f"browser-idle-close-{state.slug}",
        )

    async def _auto_close_after_capture(
        self, provider_slug: str, state: _PageState, capture_version: int
    ) -> None:
        try:
            result = self._sleep(self._capture_close_delay)
            if inspect.isawaitable(result):
                await result
        except asyncio.CancelledError:
            return
        current = self._page_states.get(provider_slug)
        if current is not state or state.manual or self._is_recovery_active(provider_slug):
            return
        with self._credentials_lock:
            latest_version = self._capture_versions[provider_slug]
        if latest_version != capture_version:
            return
        await self._close_page(provider_slug, state)

    async def _schedule_post_recovery_close(self, provider_slug: str) -> None:
        if self._closing or self._closed or not self._pw.running:
            return
        with suppress(Exception):
            await self._pw.call(self._schedule_auto_close_for_provider(provider_slug))

    async def _schedule_auto_close_for_provider(self, provider_slug: str) -> None:
        state = self._page_states.get(provider_slug)
        if state is None or state.manual:
            return
        with self._credentials_lock:
            version = self._capture_versions[provider_slug]
        self._schedule_auto_close(state, version)

    async def _close_failed_recovery_page(self, provider_slug: str) -> None:
        """Close only the automatic page left by a failed recovery.

        This coroutine runs on the Playwright loop. A page promoted by a
        public/manual open is deliberately left alone, even when it belongs to
        the same provider as the failed recovery.
        """

        state = self._page_states.get(provider_slug)
        if state is None or state.manual:
            return
        await self._close_page(provider_slug, state)

    async def _browser_is_idle_for_release(self, *, other_recoveries: bool) -> bool:
        """Return whether it is safe to release browser resources.

        This runs on the Playwright loop while the host lifecycle lock is held.
        The host loop supplies whether another recovery is active. Do not
        inspect or compare host-loop ``asyncio.Task`` objects here: this
        callback runs on the dedicated Playwright loop.
        """

        if (
            self._pages
            or self._page_states
            or self._auto_open_batch_active
            or any(not task.done() for task in self._auto_open_tasks)
            or other_recoveries
        ):
            return False
        return True

    async def _cleanup_failed_recovery(self, provider_slug: str) -> None:
        """Clean up a failed headless recovery without touching manual pages."""

        try:
            async with self._lifecycle_lock:
                if self._pw.running:
                    with suppress(Exception):
                        await self._pw.call(self._close_failed_recovery_page(provider_slug))

                # Remove this recovery before deciding whether the browser is
                # idle. The lifecycle lock prevents a concurrent open or close
                # from racing the page/resource decision.
                with self._recovery_state_lock:
                    self._recovery_active.discard(provider_slug)
                    other_recoveries = bool(self._recovery_active)

                if self._closing or self._closed or not self._pw.running:
                    return

                idle = False
                with suppress(Exception):
                    idle = await self._pw.call(
                        self._browser_is_idle_for_release(
                            other_recoveries=other_recoveries,
                        )
                    )
                if idle:
                    with suppress(Exception):
                        await self._pw.call(self._close_browser())
        finally:
            # Even if Playwright is already gone or a cleanup call failed, do
            # not leave the provider marked as recovering.
            with self._recovery_state_lock:
                self._recovery_active.discard(provider_slug)

    # ------------------------------------------------------------------
    # Credential source and recovery coordination
    # ------------------------------------------------------------------

    async def get_credentials(self, provider_slug: str) -> BrowserCredentials | None:
        with self._credentials_lock:
            return self._credentials.get(provider_slug)

    async def refresh_credentials(
        self, provider_slug: str, stale_authorization: str | None = None
    ) -> BrowserCredentials | None:
        self._require_provider(provider_slug)
        if self._closing or self._closed:
            return None
        current = await self.get_credentials(provider_slug)
        if (
            stale_authorization is not None
            and current is not None
            and current.authorization != stale_authorization
        ):
            return current

        async with self._refresh_locks[provider_slug]:
            if self._closing or self._closed:
                return None
            # Recheck all state under the per-provider creation lock. This is
            # what makes simultaneous 401s share one active recovery task
            # instead of opening/reloading the same page more than once.
            existing_task = self._recovery_tasks.get(provider_slug)
            if existing_task is not None and not existing_task.done():
                task = existing_task
            else:
                if existing_task is not None:
                    self._recovery_tasks.pop(provider_slug, None)
                if self._now() < self._recovery_failure_until.get(provider_slug, 0.0):
                    return None

                with self._credentials_lock:
                    previous_version = self._capture_versions[provider_slug]
                previous_authorization = stale_authorization or (
                    current.authorization if current is not None else None
                )
                task = asyncio.create_task(
                    self._run_recovery(
                        provider_slug,
                        previous_authorization=previous_authorization,
                        previous_version=previous_version,
                    ),
                    name=f"browser-recovery-{provider_slug}",
                )
                self._recovery_tasks[provider_slug] = task
                with self._recovery_state_lock:
                    self._recovery_active.add(provider_slug)
        try:
            return await asyncio.shield(task)
        finally:
            # The task removes itself on completion. This only handles a
            # caller that is cancelled while the shared recovery continues.
            if task.done() and self._recovery_tasks.get(provider_slug) is task:
                self._recovery_tasks.pop(provider_slug, None)

    async def _run_recovery(
        self,
        provider_slug: str,
        *,
        previous_authorization: str | None,
        previous_version: int,
    ) -> BrowserCredentials | None:
        result: BrowserCredentials | None = None
        failed = False
        try:
            # The lock covers the complete recovery, including its capture
            # wait. close()/release_idle() therefore cannot close its page or
            # context while this task is active.
            async with self._lifecycle_lock:
                if self._closing or self._closed:
                    failed = True
                    return None
                await self._ensure_browser_locked()
                if self._closing or self._closed:
                    failed = True
                    return None
                event = self._event_for_current_loop(provider_slug)
                event.clear()
                await self._open_provider_on_pw(
                    provider_slug,
                    reload=True,
                    focus=False,
                    manual=False,
                    auto_open=False,
                )
                result = await self._wait_for_capture(
                    provider_slug,
                    previous_authorization=previous_authorization,
                    previous_version=previous_version,
                    event=event,
                )
                failed = result is None
            return result
        except asyncio.CancelledError:
            failed = True
            raise
        except Exception:
            # Provider contracts expose a generic authentication failure; do
            # not leak Playwright errors or any request material.
            failed = True
            return None
        finally:
            if failed:
                self._recovery_failure_until[provider_slug] = (
                    self._now() + self._recovery_failure_cooldown
                )
                if self.headless:
                    with suppress(BaseException):
                        await self._cleanup_failed_recovery(provider_slug)
                else:
                    with self._recovery_state_lock:
                        self._recovery_active.discard(provider_slug)
            else:
                with self._recovery_state_lock:
                    self._recovery_active.discard(provider_slug)
            if result is not None:
                await self._schedule_post_recovery_close(provider_slug)
            current_task = asyncio.current_task()
            if current_task is not None and self._recovery_tasks.get(provider_slug) is current_task:
                self._recovery_tasks.pop(provider_slug, None)

    async def _wait_for_capture(
        self,
        provider_slug: str,
        *,
        previous_authorization: str | None,
        previous_version: int,
        event: asyncio.Event,
    ) -> BrowserCredentials | None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._capture_timeout
        while True:
            # Clear before checking the version. If a capture arrives after
            # the check, event.set() remains observable by the following wait;
            # clearing after the check would lose that notification.
            event.clear()
            current = await self.get_credentials(provider_slug)
            with self._credentials_lock:
                version = self._capture_versions[provider_slug]
            if current is not None and version > previous_version:
                # previous_authorization is intentionally not used as the
                # success criterion: a valid recapture of the same bearer is a
                # new capture and must be observable.
                return current

            remaining = deadline - loop.time()
            if remaining <= 0:
                return None
            try:
                await asyncio.wait_for(event.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                return None

    def _event_for_current_loop(self, provider_slug: str) -> asyncio.Event:
        event = self._credential_events.get(provider_slug)
        loop = asyncio.get_running_loop()
        if event is None:
            event = asyncio.Event()
            self._credential_events[provider_slug] = event
            return event
        # asyncio.Event is lazily bound in supported Python versions. If a
        # manager is reused from a fresh loop, replace an unused old event.
        bound_loop = getattr(event, "_loop", None)
        if bound_loop is not None and bound_loop is not loop and not event.is_set():
            event = asyncio.Event()
            self._credential_events[provider_slug] = event
        return event

    def _is_recovery_active(self, provider_slug: str) -> bool:
        with self._recovery_state_lock:
            return provider_slug in self._recovery_active

    def _now(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return time.monotonic()

    # ------------------------------------------------------------------
    # Public status and provider helpers
    # ------------------------------------------------------------------

    def status(self) -> list[dict]:
        with self._credentials_lock:
            result = []
            for provider in self.providers.values():
                credentials = self._credentials.get(provider.slug)
                result.append(
                    {
                        "slug": provider.slug,
                        "name": provider.name,
                        "authenticated": credentials is not None,
                        "captured_at": credentials.captured_at if credentials else None,
                        "requires_device_id": provider.requires_device_id,
                        "device_id_captured": bool(credentials and credentials.device_id),
                    }
                )
            return result

    def _provider_for_url(self, url: str) -> ProviderConfig | None:
        for provider in self.providers.values():
            base = provider.base_url.rstrip("/")
            candidate = url.split("?", 1)[0].rstrip("/")
            if candidate == base or candidate.startswith(base + "/"):
                return provider
        return None

    def _require_provider(self, provider_slug: str) -> ProviderConfig:
        try:
            return self.providers[provider_slug]
        except KeyError as exc:
            raise KeyError(f"unknown provider: {provider_slug}") from exc

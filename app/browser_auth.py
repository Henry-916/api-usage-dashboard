from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Coroutine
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
    Playwright driver. Keep Playwright off the ASGI loop.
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


class CredentialSource(Protocol):
    async def get_credentials(self, provider_slug: str) -> BrowserCredentials | None:
        ...

    async def refresh_credentials(
        self, provider_slug: str, stale_authorization: str | None = None
    ) -> BrowserCredentials | None:
        ...


class BrowserAuthManager:
    """Capture dashboard auth headers from a persistent local browser session.

    Sensitive header values stay in process memory only. The persistent browser
    profile is stored under data/ (gitignored) so website login sessions survive
    application restarts without copying tokens into .env files.

    Playwright runs on a dedicated thread because Windows + uvicorn --reload
    uses SelectorEventLoop, which cannot spawn the Playwright driver subprocess.
    """

    def __init__(
        self,
        providers: tuple[ProviderConfig, ...],
        *,
        profile_path: Path,
        headless: bool = False,
        auto_open: bool = True,
    ) -> None:
        self.providers = {provider.slug: provider for provider in providers}
        self.profile_path = profile_path
        self.headless = headless
        self.auto_open = auto_open
        self._playwright = None
        self._context: BrowserContext | None = None
        self._pages: dict[str, Page] = {}
        self._credentials: dict[str, BrowserCredentials] = {}
        self._credentials_lock = threading.Lock()
        self._credential_events: dict[str, asyncio.Event] = {
            slug: asyncio.Event() for slug in self.providers
        }
        self._refresh_locks: dict[str, asyncio.Lock] = {
            slug: asyncio.Lock() for slug in self.providers
        }
        self._start_lock = asyncio.Lock()
        self._pw = _PlaywrightLoop()
        self._host_loop: asyncio.AbstractEventLoop | None = None
        self._started = False

    async def start(self) -> None:
        async with self._start_lock:
            await self._start_locked()

    async def _start_locked(self) -> None:
        if self._started:
            return
        self._host_loop = asyncio.get_running_loop()
        self.profile_path.mkdir(parents=True, exist_ok=True)
        self._pw.start()
        try:
            await self._pw.call(self._start_browser())
        except BaseException:
            with suppress(Exception):
                await self._pw.call(self._close_browser())
            self._pw.stop()
            self._host_loop = None
            raise
        self._started = True

        if self.auto_open:
            await asyncio.gather(
                *(self._open_provider_on_pw(slug, focus=False) for slug in self.providers),
                return_exceptions=True,
            )

    async def _start_browser(self) -> None:
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_path),
            headless=self.headless,
        )
        self._context.on("request", self._on_request)

    async def close(self) -> None:
        async with self._start_lock:
            if self._pw.running:
                with suppress(Exception):
                    await self._pw.call(self._close_browser())
                self._pw.stop()
            self._pages.clear()
            self._started = False
            self._host_loop = None

    async def _close_browser(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
        self._pages.clear()

    def _on_request(self, request: Request) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self._capture_request(request))

    async def _capture_request(self, request: Request) -> None:
        provider = self._provider_for_url(request.url)
        if provider is None:
            return
        try:
            headers = await request.all_headers()
        except Exception:
            headers = request.headers

        authorization = headers.get("authorization")
        if not authorization or not authorization.lower().startswith("bearer "):
            return

        device_id = headers.get("x-device-id")
        credentials = BrowserCredentials(
            authorization=authorization,
            device_id=device_id,
            captured_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._credentials_lock:
            self._credentials[provider.slug] = credentials
        host = self._host_loop
        event = self._credential_events[provider.slug]
        if host is not None and host.is_running():
            host.call_soon_threadsafe(event.set)

    def _provider_for_url(self, url: str) -> ProviderConfig | None:
        for provider in self.providers.values():
            if url.startswith(provider.base_url):
                return provider
        return None

    async def get_credentials(self, provider_slug: str) -> BrowserCredentials | None:
        with self._credentials_lock:
            return self._credentials.get(provider_slug)

    async def refresh_credentials(
        self, provider_slug: str, stale_authorization: str | None = None
    ) -> BrowserCredentials | None:
        self._require_provider(provider_slug)
        async with self._refresh_locks[provider_slug]:
            current = await self.get_credentials(provider_slug)
            if (
                stale_authorization is not None
                and current is not None
                and current.authorization != stale_authorization
            ):
                return current

            previous = current
            previous_authorization = stale_authorization or (previous.authorization if previous else None)
            event = self._credential_events[provider_slug]
            event.clear()
            await self.open_provider(provider_slug, reload=True, focus=False)

            loop = asyncio.get_running_loop()
            deadline = loop.time() + 5.0
            while loop.time() < deadline:
                current = await self.get_credentials(provider_slug)
                if current is not None and current.authorization != previous_authorization:
                    return current
                event.clear()
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(1.0, deadline - loop.time()))
                except TimeoutError:
                    pass

            current = await self.get_credentials(provider_slug)
            if previous_authorization is None:
                return current
            if current is not None and current.authorization != previous_authorization:
                return current
            return None

    async def open_provider(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
    ) -> None:
        self._require_provider(provider_slug)
        if not self._started:
            await self.start()
        await self._open_provider_on_pw(provider_slug, reload=reload, focus=focus)

    async def _open_provider_on_pw(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
    ) -> None:
        await self._pw.call(self._open_provider(provider_slug, reload=reload, focus=focus))

    async def _open_provider(
        self,
        provider_slug: str,
        *,
        reload: bool = False,
        focus: bool = True,
    ) -> None:
        provider = self._require_provider(provider_slug)
        assert self._context is not None

        page = self._pages.get(provider_slug)
        if page is None or page.is_closed():
            page = await self._context.new_page()
            self._pages[provider_slug] = page
            await page.goto(provider.dashboard_url, wait_until="domcontentloaded")
        elif reload:
            await page.reload(wait_until="domcontentloaded")
        else:
            current = page.url.rstrip("/")
            target_host = provider.dashboard_url.split("/dashboard", 1)[0]
            if not current.startswith(target_host):
                await page.goto(provider.dashboard_url, wait_until="domcontentloaded")

        if focus:
            await page.bring_to_front()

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

    def _require_provider(self, provider_slug: str) -> ProviderConfig:
        try:
            return self.providers[provider_slug]
        except KeyError as exc:
            raise KeyError(f"unknown provider: {provider_slug}") from exc

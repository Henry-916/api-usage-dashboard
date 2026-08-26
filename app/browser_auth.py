from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from playwright.async_api import BrowserContext, Page, Request, async_playwright

from .config import ProviderConfig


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
        self._credential_events: dict[str, asyncio.Event] = {
            slug: asyncio.Event() for slug in self.providers
        }
        self._refresh_locks: dict[str, asyncio.Lock] = {
            slug: asyncio.Lock() for slug in self.providers
        }
        self._started = False

    async def start(self) -> None:
        if self._started:
            return
        self.profile_path.mkdir(parents=True, exist_ok=True)
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_path),
            headless=self.headless,
        )
        self._context.on("request", self._on_request)
        self._started = True

        if self.auto_open:
            await asyncio.gather(
                *(self.open_provider(slug, focus=False) for slug in self.providers),
                return_exceptions=True,
            )

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
            self._context = None
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
        self._pages.clear()
        self._started = False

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
        self._credentials[provider.slug] = BrowserCredentials(
            authorization=authorization,
            device_id=device_id,
            captured_at=datetime.now(timezone.utc).isoformat(),
        )
        self._credential_events[provider.slug].set()

    def _provider_for_url(self, url: str) -> ProviderConfig | None:
        for provider in self.providers.values():
            if url.startswith(provider.base_url):
                return provider
        return None

    async def get_credentials(self, provider_slug: str) -> BrowserCredentials | None:
        return self._credentials.get(provider_slug)

    async def refresh_credentials(
        self, provider_slug: str, stale_authorization: str | None = None
    ) -> BrowserCredentials | None:
        self._require_provider(provider_slug)
        async with self._refresh_locks[provider_slug]:
            current = self._credentials.get(provider_slug)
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
                current = self._credentials.get(provider_slug)
                if current is not None and current.authorization != previous_authorization:
                    return current
                event.clear()
                try:
                    await asyncio.wait_for(event.wait(), timeout=min(1.0, deadline - loop.time()))
                except TimeoutError:
                    pass

            current = self._credentials.get(provider_slug)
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
        provider = self._require_provider(provider_slug)
        if not self._started:
            await self.start()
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

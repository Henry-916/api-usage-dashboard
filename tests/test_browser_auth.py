import asyncio

from playwright.async_api import async_playwright

from app.browser_auth import _PlaywrightLoop


def test_playwright_driver_starts_from_selector_loop():
    async def start_and_stop_driver():
        playwright = await async_playwright().start()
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

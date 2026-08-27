from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .browser_auth import BrowserAuthManager
from .config import BROWSER_AUTO_OPEN, BROWSER_HEADLESS, BROWSER_PROFILE_PATH, COLLECT_INTERVAL_SECONDS, DATABASE_PATH, PROVIDERS
from .db import SnapshotStore
from .service import AnalyticsUnavailable, DashboardService

store = SnapshotStore(DATABASE_PATH)
auth_manager = BrowserAuthManager(PROVIDERS, profile_path=BROWSER_PROFILE_PATH, headless=BROWSER_HEADLESS, auto_open=BROWSER_AUTO_OPEN)
service = DashboardService(store, auth_manager)
collector_task: asyncio.Task | None = None


async def collector_loop() -> None:
    while True:
        try:
            await service.refresh()
        except Exception:
            pass
        await asyncio.sleep(COLLECT_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global collector_task
    await store.init()
    await auth_manager.start()
    try:
        await service.refresh()
    except Exception:
        pass
    collector_task = asyncio.create_task(collector_loop(), name="usage-collector")
    yield
    if collector_task:
        collector_task.cancel()
        with suppress(asyncio.CancelledError):
            await collector_task
    await service.close()
    await auth_manager.close()


app = FastAPI(title="API Usage Dashboard", version="0.3.0", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")

@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "collector_interval_seconds": COLLECT_INTERVAL_SECONDS, "browser_headless": BROWSER_HEADLESS}

@app.get("/api/providers")
async def providers() -> list[dict]:
    return service.provider_status()

@app.get("/api/auth/status")
async def auth_status() -> list[dict]:
    return auth_manager.status()

@app.post("/api/auth/open/{provider_slug}")
async def open_auth(provider_slug: str) -> list[dict]:
    try:
        return await service.open_login(provider_slug)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

@app.get("/api/dashboard")
async def dashboard() -> list[dict]:
    return await service.dashboard()

@app.post("/api/refresh")
async def refresh() -> list[dict]:
    return await service.refresh()

@app.get("/api/usage")
async def usage(limit: int = Query(default=40, ge=1, le=100)) -> list[dict]:
    return await service.recent_usage(limit=limit)

@app.get("/api/history")
async def history(hours: int = Query(default=168, ge=1, le=2160)) -> list[dict]:
    return await store.history(hours=hours)

@app.get("/api/analytics/models")
async def analytics_models():
    try:
        return await service.analytics_models()
    except AnalyticsUnavailable as exc:
        return JSONResponse(status_code=503, content=exc.payload)

@app.get("/api/analytics/token-trend")
async def analytics_token_trend(model: str = Query(..., min_length=1, max_length=200)):
    normalized = model.strip()
    if not normalized:
        raise HTTPException(status_code=422, detail="model must not be blank")
    try:
        return await service.analytics_token_trend(model=normalized)
    except AnalyticsUnavailable as exc:
        return JSONResponse(status_code=503, content=exc.payload)

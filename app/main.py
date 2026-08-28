from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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

# In-process collector health state (no sensitive data persisted).
_collector_state: dict[str, Any] = {
    "last_attempt_at": None,
    "last_success_at": None,
    "last_error": None,
}


def _record_collector_attempt() -> None:
    _collector_state["last_attempt_at"] = datetime.now(timezone.utc).isoformat()


def _record_collector_success() -> None:
    _collector_state["last_success_at"] = datetime.now(timezone.utc).isoformat()
    _collector_state["last_error"] = None


def _record_collector_error(exc: Exception) -> None:
    # Store the error type/message only; never include credentials, auth
    # headers, cookies, or device IDs from the exception.
    _collector_state["last_error"] = f"{type(exc).__name__}: {exc}"


async def collector_loop() -> None:
    while True:
        _record_collector_attempt()
        try:
            await service.refresh()
            _record_collector_success()
        except Exception as exc:
            _record_collector_error(exc)
        await asyncio.sleep(COLLECT_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global collector_task
    await store.init()
    await auth_manager.start()
    _record_collector_attempt()
    try:
        await service.refresh()
        _record_collector_success()
    except Exception as exc:
        _record_collector_error(exc)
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
    return {
        "ok": _collector_state["last_error"] is None,
        "collector_interval_seconds": COLLECT_INTERVAL_SECONDS,
        "browser_headless": BROWSER_HEADLESS,
        "last_attempt_at": _collector_state["last_attempt_at"],
        "last_success_at": _collector_state["last_success_at"],
        "last_error": _collector_state["last_error"],
    }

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
async def usage(limit: int = Query(default=40, ge=1, le=100)):
    try:
        return await service.recent_usage(limit=limit)
    except AnalyticsUnavailable as exc:
        return JSONResponse(status_code=503, content=exc.payload)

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

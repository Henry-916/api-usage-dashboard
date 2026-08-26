from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from fastapi import FastAPI, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import COLLECT_INTERVAL_SECONDS, DATABASE_PATH
from .db import SnapshotStore
from .service import DashboardService

store = SnapshotStore(DATABASE_PATH)
service = DashboardService(store)
collector_task: asyncio.Task | None = None


async def collector_loop() -> None:
    while True:
        try:
            await service.refresh()
        except Exception:
            # A failed provider is captured as an error snapshot; this protects the loop itself.
            pass
        await asyncio.sleep(COLLECT_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global collector_task
    await store.init()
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


app = FastAPI(title="API Usage Dashboard", version="0.1.0", lifespan=lifespan)
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {"ok": True, "collector_interval_seconds": COLLECT_INTERVAL_SECONDS}


@app.get("/api/providers")
async def providers() -> list[dict]:
    return service.provider_status()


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

# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. Single Python package (`app/`), static frontend in `app/static/`, tests in `tests/`. Python `>=3.11`. No lint, formatter, typecheck, lockfile, or CI is configured.

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
pytest
pytest tests/test_provider.py
pytest tests/test_provider.py::test_snapshot_and_usage_parsing
```

Runtime install without tests: `python -m pip install -e .`. Playwright Chromium is required to run the app, not the current unit tests.

## Layout

- `app.main:app` — ASGI entry, lifespan, `/static`, API routes
- `app.config` — `.env` via `python-dotenv`; provider URLs/slugs live here
- `app.browser_auth` — persistent Chromium on a dedicated Proactor thread; captures `Authorization` / `X-Device-ID` into process memory
- `app.provider` — shared adapter for `/auth/me`, `/usage/dashboard/stats`, `/usage`; 401/403 refresh-and-retry once
- `app.service` — concurrent refresh, snapshot save, usage aggregation
- `app.db` — SQLite snapshots only (`data/usage.db`)

Providers (`uuapi`, `yundu`, `mytokk`) share one adapter. MyTokk also needs `X-Device-ID` captured from browser traffic.

## Auth and data

Do not put Bearer tokens, passwords, or cookies in `.env`, SQLite, or logs. Credentials stay in memory; website sessions live in `data/browser-profile/` (gitignored, treat as secret). First login requires `BROWSER_HEADLESS=false`. Bind to `127.0.0.1` only.

Startup initializes SQLite, starts Playwright, optionally opens all three dashboards, refreshes once, then collects on `COLLECT_INTERVAL_SECONDS` (default 600, floor 60). Default timezone is `Asia/Shanghai`.

On Windows, `uvicorn --reload` uses `SelectorEventLoop`, which cannot spawn Playwright's driver. Do not call `async_playwright()` on the ASGI loop; keep Playwright on the dedicated thread in `app.browser_auth`.

## Tests

`tests/test_provider.py` uses `httpx.MockTransport` and fake credentials. It does not hit real providers or need a browser/login. There is no integration suite.

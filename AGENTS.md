# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. Python `>=3.11`, static frontend in `app/static/`, tests in `tests/`. User-facing setup lives in `README.md`; if it conflicts with code, trust `app.config`, routes, and tests.

## Start Here

- `app.main:app` is the ASGI entry. It serves `app/static/index.html`, mounts `/static`, starts browser auth, runs an initial snapshot refresh, then the background collector.
- `app.config` loads `.env` at import time and validates `TIMEZONE`. Collector interval defaults to 600s and is clamped to ≥60s. `DEFAULT_TREND_MODEL` is the first recommendation fallback.
- `app.models` holds shared dataclasses (`AccountSnapshot`, `UsageRecord`, `ModelUsageStat`, `TokenTrendPoint`).
- `app.provider.UsageProviderClient` owns upstream HTTP, auth headers, envelope unwrapping, and provider-specific parsing. Snapshot fetch failures become `AccountSnapshot.error`, not HTTP 503.
- `app.service.DashboardService` owns provider concurrency, ordering, partial-failure envelopes, date ranges, and recommended-model selection. Snapshot `refresh()` is serialized by `_refresh_lock`; provider calls run concurrently via `asyncio.gather`.
- `app.analytics` is pure aggregation and cost-comparability. Do not add HTTP, FastAPI, SQLite, or global provider access there.
- `app.db` persists account snapshots only (`data/usage.db`). Usage analytics are fetched upstream on demand. `/api/history` reads local snapshot history; `/api/health` exposes collector timestamps/error type only.
- `app.browser_auth` runs persistent Chromium on a dedicated thread (Proactor on Windows). Required because Windows + `uvicorn --reload` uses SelectorEventLoop, which cannot spawn the Playwright driver.
- Frontend: `app.js` owns module loading and request lifecycle; `charts.js` owns Chart.js instances/teardown; `trend-selection.js` owns trend “全部模型” encoding/storage.

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
pytest
node --test tests/test_trend_selection.js
python scripts/probe_analytics_contract.py
```

- `pytest` uses `httpx.MockTransport` / fakes; it does not hit real providers.
- The probe is interactive: it opens the three dashboards, waits for Enter, then does read-only GETs against a live local login session. Print status/field types only — never credentials or response bodies.
- VS Code: `.vscode/launch.json`. Bind only to `127.0.0.1:8765`.

## Change Workflow

- Start with the owning module and its neighboring test (`tests/test_<module>.py`; trend-selection uses `tests/test_trend_selection.js`).
- After a Python edit, run the narrowest relevant test first, then full `pytest` when shared service/provider behavior changed.
- For frontend edits: `node --check app/static/app.js app/static/charts.js app/static/trend-selection.js`, `git diff --check`, and `node --test tests/test_trend_selection.js` when `trend-selection.js` changed. Verify `http://127.0.0.1:8765/` when a server is available.
- Keep the dashboard desktop-only unless the user explicitly changes that. Preserve the current open table sections; do not wrap Recent Usage in a full-width panel.

## Analytics contracts

- Model list: `/usage/dashboard/models` with `model_source=requested`; do not forward the selected model. Range is **today** (`build_analytics_range(days=0)`).
- Token trend: `/usage/dashboard/snapshot-v2` with a concrete `model`, `granularity=hour`, `include_trend=true`, `include_model_stats=false`, `include_group_stats=false`. Range is **yesterday → today**. Do not describe the displayed range as a rolling “last 24 hours”.
- `/api/usage` route default is `limit=40`; the UI requests `?limit=50`. Each provider is asked for page 1 (`page_size` capped at 100); `DashboardService` merges/sorts then applies `limit`. Recent Usage pagination and its model filter are client-side on that returned set — not full-history or server-side model pagination.
- At least one successful provider → HTTP 200 with `partial`; all providers failing → 503. Empty success (`items=[]`, `partial=false`) is valid when providers succeed with no rows.
- Token/request counts may be summed across providers. Costs may only be summed inside the same explicit `cost_group`; missing costs stay `null` (never 0). Cache hit rate is computed after aggregation: `cache_read / (input + cache_read + cache_creation) * 100`. Output tokens are not in the denominator.
- Default config migrates all three provider cost groups to `CNY` and currency labels to `￥` (`app.config`). README still documents the old per-provider groups; trust `app.config` / `.env.example`. Only combine costs when the configured units are genuinely comparable.
- Model actual-cost component breakdowns are scanned from `/usage` with a 5-page cap; truncated scans leave those component costs `null`.

## Auth and data

Never put Bearer tokens, passwords, cookies, device IDs, or browser-session material in `.env`, SQLite, logs, tests, fixtures, or reports. Credentials stay in process memory. `data/` (SQLite + `browser-profile/`) is gitignored and sensitive. Bind to `127.0.0.1` only. MyTokk requires `X-Device-ID`.

`BROWSER_AUTO_OPEN=true` opens provider dashboards at startup. Use `BROWSER_HEADLESS` and `BROWSER_PROFILE_PATH` deliberately when debugging; never inspect or print captured credential values.

## Frontend

Load analytics modules independently (`Promise.allSettled`). Do not restore a single `Promise.all()` that blanks the page on one module failure.

Trend selector includes “全部模型”: that is a **client-side fan-out** of per-model `/api/analytics/token-trend` requests (`trend-selection.js`), not an upstream all-models query. Changing the selector requests trend only. Abort stale trend requests before applying a newer selection. The 60s poll must not poll models; it refreshes the current trend selection. Silent polls must not abort or interrupt an in-flight user-initiated trend request.

If a newly added frontend control is missing while the source contains it, check the served HTML, script URL (`app.js` / `charts.js` / `trend-selection.js`), and browser cache before changing data logic.

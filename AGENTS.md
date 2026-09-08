# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. The only Python package is `app`; the frontend is plain static JavaScript in `app/static/`, with tests in `tests/`. When prose conflicts with executable code, trust `app.config`, route code, and tests.

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

- `.env` is loaded at import time; `TIMEZONE` must be a valid `zoneinfo` name. Install Chromium before starting the app.
- Run Python tests with `pytest`; useful focused commands are `pytest tests/test_service.py -q`, `pytest tests/test_provider.py -q`, and `pytest tests/test_service.py::test_models_partial_result_preserves_provider_errors_and_uses_latest_model -q`.
- Frontend verification is `node --test tests/test_trend_selection.js`, one `node --check` invocation per file (`app/static/app.js`, `app/static/charts.js`, and `app/static/trend-selection.js`), and `git diff --check`.
- `python scripts/vendor_assets.py` intentionally downloads and replaces vendored Chart.js/font assets; run it only for an asset refresh, not as a normal build or test step.
- `python scripts/probe_analytics_contract.py` is interactive and read-only: it needs a locally authenticated browser profile and prints provider/status information, counts, selected field types, and failure summaries; it must not print credential values or complete upstream responses.
- There is no configured lint, typecheck, frontend build/package manager, CI workflow, or lockfile. The dashboard is `http://127.0.0.1:8765`; bind it locally only.

## Architecture

- `app.main:app` serves `app/static/index.html` and `/static`; lifespan initializes SQLite and browser auth, refreshes one snapshot, starts the collector, then cancels/cleans up on shutdown.
- `app.config` owns `.env` loading, timezone validation, provider definitions, browser/database paths, and collector timing. `COLLECT_INTERVAL_SECONDS` defaults to 600 and is clamped to at least 60 seconds; `DATABASE_PATH` and `BROWSER_PROFILE_PATH` are configurable. `.env.example` defaults all provider cost groups to `CNY`.
- `app.provider.UsageProviderClient` owns upstream GETs, browser-derived auth headers, envelope unwrapping, one credential-refresh retry, and provider parsing. Snapshot failures become `AccountSnapshot.error`; analytics returns partial data or HTTP 503.
- `app.service.DashboardService` owns provider concurrency/order, refresh locking, analytics ranges, aggregation envelopes, and recommended-model selection.
- Recommended trend model order is `DEFAULT_TREND_MODEL` when present in today’s model set, then latest model from `/usage`, then highest-token model, then a stable model-name fallback.
- Keep `app.analytics` pure: no HTTP, FastAPI, SQLite, or global provider access. `app.db` stores account snapshots; usage and trends are fetched upstream on demand.
- Frontend ownership is split between `app.js` (loading/request lifecycle), `charts.js` (Chart.js instances and teardown), and `trend-selection.js` (selection, storage, and fan-out).

## Runtime And Security

- On Windows, Playwright runs on a dedicated thread with a `ProactorEventLoop`; `uvicorn --reload` uses a selector loop that cannot spawn the Playwright driver.
- Authentication uses a persistent Chromium profile. `BROWSER_AUTO_OPEN`, `BROWSER_HEADLESS`, and `BROWSER_PROFILE_PATH` control browser behavior. The default `data/usage.db` and `data/browser-profile/` paths are sensitive and gitignored; custom paths need equivalent protection.
- Captured API authorization/device headers remain in process memory only, while the persistent Chromium profile necessarily stores website session state on disk. Never put real Bearer tokens, passwords, cookies, access tokens, device IDs, or browser-session material in config, SQLite, logs, fixtures, or reports. MyTokk requires `X-Device-ID`; synthetic test sentinels are acceptable in tests.
- Collector and provider errors are exposed through API responses, so keep exception messages redacted and never include credentials, cookies, device IDs, or raw headers.

## Analytics Contracts

- Model discovery calls `/usage/dashboard/models` with `model_source=requested`, no selected model, and today’s range (`build_analytics_range(days=0)`).
- Token trends call `/usage/dashboard/snapshot-v2` for a concrete model with hourly granularity, `include_trend=true`, and model/group stats disabled. The displayed range is yesterday through today, not a rolling “last 24 hours”.
- `/api/usage` defaults to `limit=40`; the UI requests `limit=50`. Each provider gets page 1 with `page_size` capped at 100; the service merges/sorts and applies the final limit. Recent Usage pagination and model filtering are client-side.
- Any successful provider yields HTTP 200 with `partial` when needed; all providers failing yields HTTP 503. A successful empty result is `items=[]`, `partial=false`.
- Sum token/request counts across providers when appropriate. Sum costs only within the same explicit `cost_group`; missing costs stay `null`, never zero. Cache hit rate is `cache_read / (input + cache_read + cache_creation) * 100`; output tokens are excluded.
- Actual-cost component scans stop after five `/usage` pages; truncated scans must leave those component costs `null`.

## Frontend Pitfalls

- Load analytics modules independently with `Promise.allSettled`; one module failure must not blank the page.
- “全部模型” is synthetic client-side fan-out: issue one `/api/analytics/token-trend` request per model, merge fulfilled results, and report partial failures. Do not send it as an upstream all-model query.
- On trend changes, abort stale user requests and use the sequence guard before rendering newer results. The 60-second poll refreshes the current selection, does not reload models, and skips a silent refresh while a user trend request is in flight.
- Trend responses use an in-memory per-model cache in `trend-cache.js` with a 45-second TTL and 32-entry LRU limit; failed responses are not cached, while the 60-second poll and manual refresh bypass the cache.
- The served script order in `app/static/index.html` is vendored Chart.js, `charts.js`, `trend-selection.js`, `trend-cache.js`, then `app.js`; check it and the actual served HTML before changing data logic for a missing browser control.

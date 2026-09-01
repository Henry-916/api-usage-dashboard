# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. Python is `>=3.11`; the frontend is plain static JavaScript in `app/static/`, and tests live in `tests/`. When README and code disagree, trust `app.config`, route code, and tests.

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
```

- `.env` is loaded at import time; `TIMEZONE` must be a valid `zoneinfo` name. Playwright Chromium must be installed before starting the app.
- Full Python tests: `pytest`; focused tests: `pytest tests/test_service.py -q` or `pytest tests/test_service.py::test_name -q`.
- Frontend tests/checks: `node --test tests/test_trend_selection.js`, `node --check app/static/app.js app/static/charts.js app/static/trend-selection.js`, and `git diff --check`.
- `python scripts/probe_analytics_contract.py` is an interactive, read-only probe requiring a local authenticated browser profile; print only statuses, field names, and types.
- There is no repository-configured lint, typecheck, CI, frontend package manager/build, or lockfile to run or update.
- The dashboard is at `http://127.0.0.1:8765`; bind locally only. `.vscode/launch.json` has equivalent launch configurations.

## Architecture

- `app.main:app` serves `app/static/index.html`, mounts `/static`, initializes SQLite and browser auth, performs one snapshot refresh, then starts the collector; shutdown cancels the collector and closes clients/auth.
- `app.config` owns `.env` loading, timezone validation, provider definitions, browser/database paths, and the collector interval (default 600s, minimum 60s). Defaults in `.env.example` use `CNY` cost groups and `￥` labels.
- `app.provider.UsageProviderClient` owns upstream GETs, auth headers, envelope unwrapping, retries, and provider parsing. Snapshot failures become `AccountSnapshot.error`; analytics failures use partial envelopes or HTTP 503.
- `app.service.DashboardService` owns provider concurrency/order, refresh locking, analytics ranges, aggregation envelopes, and recommended-model selection.
- Keep `app.analytics` pure aggregation/cost-comparability logic; do not add HTTP, FastAPI, SQLite, or global provider access there. `app.db` stores account snapshots only; usage/trends are fetched upstream on demand.
- Frontend ownership: `app.js` handles module loading/request lifecycle, `charts.js` owns Chart.js instances/teardown, and `trend-selection.js` owns trend selection/storage/fan-out.

## Runtime And Security

- On Windows, Playwright runs on a dedicated thread with a `ProactorEventLoop` because `uvicorn --reload` uses a selector loop that cannot spawn the Playwright driver.
- `BROWSER_AUTO_OPEN=true` opens provider dashboards at startup; `BROWSER_HEADLESS` and `BROWSER_PROFILE_PATH` control browser visibility and persistent state. `data/usage.db` and `data/browser-profile/` are sensitive and gitignored.
- Credentials stay in process memory. Never put Bearer tokens, passwords, cookies, access tokens, device IDs, or browser-session material in config, SQLite, logs, tests, fixtures, or reports. MyTokk requires `X-Device-ID`.

## Analytics Contracts

- Model discovery calls `/usage/dashboard/models` with `model_source=requested`, no selected model, and today’s range (`build_analytics_range(days=0)`).
- Token trends call `/usage/dashboard/snapshot-v2` for a concrete model with hourly granularity, `include_trend=true`, and model/group stats disabled. The displayed range is yesterday through today, not a rolling “last 24 hours”.
- `/api/usage` defaults to `limit=40`; the UI requests `limit=50`. Each provider gets page 1 with `page_size` capped at 100; the service merges/sorts and applies the final limit. Recent Usage pagination/model filtering is client-side on that returned set.
- Any successful provider yields HTTP 200 with `partial` when needed; all providers failing yields HTTP 503. A successful empty result is `items=[]`, `partial=false`.
- Sum token/request counts across providers when appropriate. Sum costs only within the same explicit `cost_group`; missing costs remain `null`, never zero. Cache hit rate is `cache_read / (input + cache_read + cache_creation) * 100`; output tokens are excluded.
- Actual-cost component scans are capped at five `/usage` pages; truncated scans must leave those component costs `null`.

## Frontend Pitfalls

- Load analytics modules independently with `Promise.allSettled`; one module failure must not blank the page.
- “全部模型” is a client-side fan-out of per-model `/api/analytics/token-trend` requests, not an upstream all-model query. Changing the selector requests trends only; abort stale user trend requests before applying newer results.
- The 60-second poll refreshes the current trend selection and must not poll models or interrupt an in-flight user-initiated trend request.
- If a source control is missing in the browser, check served HTML, script URLs, and browser cache before changing data logic. Keep the dashboard desktop-only and preserve the current open table sections; Recent Usage must not become a full-width panel.

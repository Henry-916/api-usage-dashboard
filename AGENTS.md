# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. Python `>=3.11`, static frontend in `app/static/`, tests in `tests/`.

## Start Here

- `app.main:app` is the ASGI entry point. It serves `app/static/index.html`, mounts `/static`, starts browser auth, and runs the background snapshot collector.
- `app.config` loads `.env` at import time. Keep local secrets and browser session data out of source, tests, logs, and reports.
- `app.provider.UsageProviderClient` owns upstream HTTP requests, authentication headers, response unwrapping, and provider-specific parsing.
- `app.service.DashboardService` owns provider concurrency, ordering, partial-failure envelopes, date ranges, and recommended-model selection.
- `app.analytics` contains pure aggregation and cost-comparability functions. Do not add HTTP, FastAPI, SQLite, or global provider access there.
- `app.db` persists account snapshots only; usage analytics are fetched from upstream on demand.
- `app.static/app.js` owns independent module loading and request lifecycle; `app.static/charts.js` owns Chart.js instances and teardown.

## Change Workflow

- Start with the owning module and its neighboring test. For Python symbol or call-site questions, use Pylance facts before changing a shared signature.
- After a code edit, run the narrowest relevant test first, then the full `pytest` suite when shared service/provider behavior changed.
- For frontend edits, run `node --check app/static/app.js`, `git diff --check`, and verify `http://127.0.0.1:8765/` when a server is available.
- Do not use a single `Promise.all()` for independent analytics modules; one provider or module failure must not blank the rest of the page.
- Keep the dashboard desktop-only unless the user explicitly changes that requirement. Preserve the current open table sections and do not reintroduce a full-width panel around Recent Usage.

## Commands

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
Copy-Item .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765 --reload
pytest
python scripts/probe_analytics_contract.py
```

## Layout

- `app.main:app` — ASGI entry and local API routes
- `app.config` — provider URLs, timezone, cost groups and browser settings
- `app.browser_auth` — persistent Chromium on a dedicated Proactor thread; captures `Authorization` / `X-Device-ID` in memory
- `app.provider` — single-provider HTTP adapter and response parsing
- `app.analytics` — pure aggregation functions only; no HTTP/FastAPI/SQLite/global provider access
- `app.service` — provider concurrency, partial failure envelopes, timezone range and default-model selection
- `app.db` — SQLite account snapshots only
- `app/static/charts.js` — Chart.js lifecycle/configuration
- `app/static/app.js` — independent UI module loading and request lifecycle
- `scripts/probe_analytics_contract.py` — safe read-only runtime probe for the three upstream analytics contracts

The main page is `app/static/index.html`; styles are split between `app/static/style.css` and `app/static/summary.css`. The repository currently has no `docs/` or `CONTRIBUTING.md`; use `README.md` for user-facing setup and contracts.

## Analytics contracts

`/usage/dashboard/models` sets `model_source=requested` and does not forward the selected model. `/usage/dashboard/snapshot-v2` sends a concrete `model`, `granularity`, `include_trend=true`, `include_model_stats=false`, `include_group_stats=false`.

`/api/usage?limit=50` asks each provider for page 1 with at most 50 records, then merges and sorts those records in `DashboardService`. Recent Usage pagination and its model filter operate on that returned set; they are not full-history or server-side model pagination. Do not describe the result as all historical calls without changing the upstream query contract.

At least one successful provider returns HTTP 200 with `partial`; all providers failing returns 503. Token/request counts may be summed across providers. Costs may only be summed inside the same explicit `cost_group`; missing costs remain `null`. Cache hit rate is calculated after aggregation: `cache_read / (input + cache_read + cache_creation) * 100`.

The current config normalizes all three default provider cost groups to `CNY` and currency labels to `￥`; legacy per-provider values are migrated by `app.config`. Only combine costs when the configured units are genuinely comparable.

## Auth and data

Never put Bearer tokens, passwords, cookies, device IDs or browser-session material in `.env`, SQLite, logs, tests, fixtures or reports. `data/browser-profile/` is gitignored and sensitive. Bind to `127.0.0.1` only. On Windows, keep Playwright on the dedicated Proactor loop in `app.browser_auth`.

`BROWSER_AUTO_OPEN=true` can open provider dashboards during startup. Use `BROWSER_HEADLESS` and `BROWSER_PROFILE_PATH` deliberately when debugging, and never inspect or print captured credential values.

## Frontend

Analytics modules load independently. Do not restore a single `Promise.all()` that makes one failed module blank the whole page. Model changes request trend only. The 60-second lightweight poll must not poll models; it refreshes Token trend for the currently selected model. Abort stale trend requests before applying a newer model selection. Silent trend polls must not interrupt an in-flight user-initiated trend request.

If a newly added frontend control is missing while the source contains it, check the served HTML, script URL, and browser cache before changing data logic; an old cached `app.js` has caused this symptom before.

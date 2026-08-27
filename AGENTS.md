# AGENTS.md

Local FastAPI dashboard for UU API, 云渡, and MyTokk. Python `>=3.11`, static frontend in `app/static/`, tests in `tests/`.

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

## Analytics contracts

`/usage/dashboard/models` sets `model_source=requested` and does not forward the selected model. `/usage/dashboard/snapshot-v2` sends a concrete `model`, `granularity`, `include_trend=true`, `include_model_stats=false`, `include_group_stats=false`.

At least one successful provider returns HTTP 200 with `partial`; all providers failing returns 503. Token/request counts may be summed across providers. Costs may only be summed inside the same explicit `cost_group`; missing costs remain `null`. Cache hit rate is calculated after aggregation: `cache_read / (input + cache_read + cache_creation) * 100`.

## Auth and data

Never put Bearer tokens, passwords, cookies, device IDs or browser-session material in `.env`, SQLite, logs, tests, fixtures or reports. `data/browser-profile/` is gitignored and sensitive. Bind to `127.0.0.1` only. On Windows, keep Playwright on the dedicated Proactor loop in `app.browser_auth`.

## Frontend

Analytics modules load independently. Do not restore a single `Promise.all()` that makes one failed module blank the whole page. Model changes request trend only. The 60-second lightweight poll must not poll models/trend. Abort stale trend requests before applying a newer model selection.

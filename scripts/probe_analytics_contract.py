from __future__ import annotations

import asyncio
from typing import Any

from app.browser_auth import BrowserAuthManager
from app.config import BROWSER_HEADLESS, BROWSER_PROFILE_PATH, PROVIDERS
from app.provider import UsageProviderClient
from app.service import build_analytics_range


def _field_types(items: list[Any], fields: tuple[str, ...]) -> dict[str, str]:
    sample = next((item for item in items if isinstance(item, dict)), None)
    if sample is None:
        return {field: "no-sample" for field in fields}
    return {field: type(sample.get(field)).__name__ if field in sample else "missing" for field in fields}


async def main() -> int:
    range_info = build_analytics_range()
    auth = BrowserAuthManager(PROVIDERS, profile_path=BROWSER_PROFILE_PATH, headless=BROWSER_HEADLESS, auto_open=True)
    clients: list[UsageProviderClient] = []
    failures = 0
    try:
        await auth.start()
        print("Analytics contract probe opened the three provider dashboards.")
        print("Log in where needed, then return here. No credential values will be printed.")
        await asyncio.to_thread(input, "Press Enter to run the read-only probe... ")
        auth_by_slug = {item["slug"]: item for item in auth.status()}
        for cfg in PROVIDERS:
            print(f"\n[{cfg.name}] {cfg.base_url}")
            status = auth_by_slug.get(cfg.slug, {})
            ready = bool(status.get("authenticated")) and (not cfg.requires_device_id or bool(status.get("device_id_captured")))
            print(f"  auth_ready: {ready}")
            if not ready:
                print("  RESULT: FAIL (login/device credential not captured)")
                failures += 1
                continue
            client = UsageProviderClient(cfg, auth)
            clients.append(client)
            try:
                models_payload = await client._get("/usage/dashboard/models", params={
                    "start_date": range_info["start_date"], "end_date": range_info["end_date"], "model_source": "requested",
                })
                if not isinstance(models_payload, dict) or not isinstance(models_payload.get("models"), list):
                    raise RuntimeError("models response is not {models: [...]} after envelope unwrap")
                models = models_payload["models"]
                print(f"  models: PASS ({len(models)} rows)")
                print("  model fields:", _field_types(models, ("model", "requests", "total_tokens", "actual_cost", "cost")))
                candidate = next((str(item.get("model")).strip() for item in models if isinstance(item, dict) and item.get("model")), None)
                if candidate is None:
                    print("  snapshot-v2: SKIP (no used model in current date range)")
                    print("  RESULT: PASS WITH EMPTY MODEL RANGE")
                    continue
                trend_payload = await client._get("/usage/dashboard/snapshot-v2", params={
                    "start_date": range_info["start_date"], "end_date": range_info["end_date"], "granularity": "hour", "model": candidate,
                    "include_trend": "true", "include_model_stats": "false", "include_group_stats": "false",
                })
                if not isinstance(trend_payload, dict) or not isinstance(trend_payload.get("trend"), list):
                    raise RuntimeError("snapshot response is not {trend: [...]} after envelope unwrap")
                trend = trend_payload["trend"]
                print(f"  snapshot-v2: PASS ({len(trend)} trend rows for one concrete model)")
                print("  trend fields:", _field_types(trend, ("date", "input_tokens", "output_tokens", "cache_creation_tokens", "cache_read_tokens", "actual_cost", "cost")))
                print("  RESULT: PASS")
            except Exception as exc:
                failures += 1
                print(f"  RESULT: FAIL ({type(exc).__name__}: {exc})")
        print(f"\nProbe complete: {len(PROVIDERS) - failures} passed, {failures} failed.")
        return 1 if failures else 0
    finally:
        if clients:
            await asyncio.gather(*(client.close() for client in clients), return_exceptions=True)
        await auth.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

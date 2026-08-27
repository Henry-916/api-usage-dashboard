from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    slug: str
    name: str
    base_url: str
    dashboard_url: str
    currency_label: str
    cost_group: str
    requires_device_id: bool = False


TIMEZONE = os.getenv("TIMEZONE", "Asia/Shanghai")
try:
    ZoneInfo(TIMEZONE)
except ZoneInfoNotFoundError as exc:
    raise RuntimeError(f"invalid TIMEZONE: {TIMEZONE}") from exc

COLLECT_INTERVAL_SECONDS = max(60, int(os.getenv("COLLECT_INTERVAL_SECONDS", "600")))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/usage.db"))
BROWSER_PROFILE_PATH = Path(os.getenv("BROWSER_PROFILE_PATH", "data/browser-profile"))
BROWSER_HEADLESS = os.getenv("BROWSER_HEADLESS", "false").strip().lower() in {"1", "true", "yes", "on"}
BROWSER_AUTO_OPEN = os.getenv("BROWSER_AUTO_OPEN", "true").strip().lower() in {"1", "true", "yes", "on"}
DEFAULT_TREND_MODEL = os.getenv("DEFAULT_TREND_MODEL", "").strip() or None

PROVIDERS = (
    ProviderConfig(
        slug="uuapi",
        name="UU API",
        base_url="https://uuapi.net/api/v1",
        dashboard_url="https://uuapi.net/dashboard",
        currency_label=os.getenv("UUAPI_CURRENCY_LABEL", "credits"),
        cost_group=os.getenv("UUAPI_COST_GROUP", "uuapi").strip() or "uuapi",
    ),
    ProviderConfig(
        slug="yundu",
        name="云渡",
        base_url="https://yundu.lol/api/v1",
        dashboard_url="https://yundu.lol/dashboard",
        currency_label=os.getenv("YUNDU_CURRENCY_LABEL", "credits"),
        cost_group=os.getenv("YUNDU_COST_GROUP", "yundu").strip() or "yundu",
    ),
    ProviderConfig(
        slug="mytokk",
        name="MyTokk",
        base_url="https://api.mytokk.com/api/v1",
        dashboard_url="https://api.mytokk.com/dashboard",
        currency_label=os.getenv("MYTOKK_CURRENCY_LABEL", "credits"),
        cost_group=os.getenv("MYTOKK_COST_GROUP", "mytokk").strip() or "mytokk",
        requires_device_id=True,
    ),
)

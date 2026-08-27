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


def _cny_currency_label(env_name: str) -> str:
    """Normalize the legacy `credits` display label to RMB for these providers."""
    value = os.getenv(env_name, "￥").strip()
    if not value or value.lower() == "credits" or value == "¥":
        return "￥"
    return value


def _cny_cost_group(env_name: str, legacy_group: str) -> str:
    """Migrate the old per-provider groups now that all three costs are confirmed CNY."""
    value = os.getenv(env_name, "CNY").strip()
    if not value or value.lower() == legacy_group.lower():
        return "CNY"
    return value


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
        currency_label=_cny_currency_label("UUAPI_CURRENCY_LABEL"),
        cost_group=_cny_cost_group("UUAPI_COST_GROUP", "uuapi"),
    ),
    ProviderConfig(
        slug="yundu",
        name="云渡",
        base_url="https://yundu.lol/api/v1",
        dashboard_url="https://yundu.lol/dashboard",
        currency_label=_cny_currency_label("YUNDU_CURRENCY_LABEL"),
        cost_group=_cny_cost_group("YUNDU_COST_GROUP", "yundu"),
    ),
    ProviderConfig(
        slug="mytokk",
        name="MyTokk",
        base_url="https://api.mytokk.com/api/v1",
        dashboard_url="https://api.mytokk.com/dashboard",
        currency_label=_cny_currency_label("MYTOKK_CURRENCY_LABEL"),
        cost_group=_cny_cost_group("MYTOKK_COST_GROUP", "mytokk"),
        requires_device_id=True,
    ),
)

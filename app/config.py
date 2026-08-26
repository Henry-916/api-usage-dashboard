from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    slug: str
    name: str
    base_url: str
    dashboard_url: str
    currency_label: str
    requires_device_id: bool = False


TIMEZONE = os.getenv("TIMEZONE", "Asia/Shanghai")
COLLECT_INTERVAL_SECONDS = max(60, int(os.getenv("COLLECT_INTERVAL_SECONDS", "600")))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/usage.db"))
BROWSER_PROFILE_PATH = Path(os.getenv("BROWSER_PROFILE_PATH", "data/browser-profile"))
BROWSER_HEADLESS = os.getenv("BROWSER_HEADLESS", "false").strip().lower() in {"1", "true", "yes", "on"}
BROWSER_AUTO_OPEN = os.getenv("BROWSER_AUTO_OPEN", "true").strip().lower() in {"1", "true", "yes", "on"}

PROVIDERS = (
    ProviderConfig(
        slug="uuapi",
        name="UU API",
        base_url="https://uuapi.net/api/v1",
        dashboard_url="https://uuapi.net/dashboard",
        currency_label=os.getenv("UUAPI_CURRENCY_LABEL", "credits"),
    ),
    ProviderConfig(
        slug="yundu",
        name="云渡",
        base_url="https://yundu.lol/api/v1",
        dashboard_url="https://yundu.lol/dashboard",
        currency_label=os.getenv("YUNDU_CURRENCY_LABEL", "credits"),
    ),
    ProviderConfig(
        slug="mytokk",
        name="MyTokk",
        base_url="https://api.mytokk.com/api/v1",
        dashboard_url="https://api.mytokk.com/dashboard",
        currency_label=os.getenv("MYTOKK_CURRENCY_LABEL", "credits"),
        requires_device_id=True,
    ),
)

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
    token_env: str
    currency_label: str
    device_id_env: str | None = None

    @property
    def bearer_token(self) -> str | None:
        value = os.getenv(self.token_env, "").strip()
        return value or None

    @property
    def device_id(self) -> str | None:
        if not self.device_id_env:
            return None
        value = os.getenv(self.device_id_env, "").strip()
        return value or None

    @property
    def configured(self) -> bool:
        return self.bearer_token is not None


TIMEZONE = os.getenv("TIMEZONE", "Asia/Shanghai")
COLLECT_INTERVAL_SECONDS = max(60, int(os.getenv("COLLECT_INTERVAL_SECONDS", "600")))
DATABASE_PATH = Path(os.getenv("DATABASE_PATH", "data/usage.db"))

PROVIDERS = (
    ProviderConfig(
        slug="uuapi",
        name="UU API",
        base_url="https://uuapi.net/api/v1",
        token_env="UUAPI_BEARER_TOKEN",
        currency_label=os.getenv("UUAPI_CURRENCY_LABEL", "credits"),
    ),
    ProviderConfig(
        slug="yundu",
        name="云渡",
        base_url="https://yundu.lol/api/v1",
        token_env="YUNDU_BEARER_TOKEN",
        currency_label=os.getenv("YUNDU_CURRENCY_LABEL", "credits"),
    ),
    ProviderConfig(
        slug="mytokk",
        name="MyTokk",
        base_url="https://api.mytokk.com/api/v1",
        token_env="MYTOKK_BEARER_TOKEN",
        currency_label=os.getenv("MYTOKK_CURRENCY_LABEL", "credits"),
        device_id_env="MYTOKK_DEVICE_ID",
    ),
)

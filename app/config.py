"""Runtime settings, read only from environment variables (no secrets in code)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from zoneinfo import ZoneInfo

DEFAULT_SITE_ID = "site-main"
DEFAULT_IMAGE_SECRET = "dev-only-insecure-secret"


def _as_bool(raw: str | None) -> bool:
    return (raw or "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite://"
    redis_url: str | None = None
    image_signing_secret: str = DEFAULT_IMAGE_SECRET
    image_url_base: str = "https://img.example.invalid"
    app_tz_name: str = "Asia/Shanghai"
    default_site_id: str = DEFAULT_SITE_ID
    image_ttl_seconds: int = 3600
    image_limit: int = 6
    token_pepper: str = ""
    app_env: str = "development"
    # The two helper endpoints (create a connect request, read the raw counter) are
    # demo/test scaffolding for this single-ticket PoC, not part of the contract;
    # they stay off unless DEMO_ROUTES=1.
    demo_routes: bool = False

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.app_tz_name)

    @classmethod
    def from_env(cls) -> Settings:
        app_env = os.environ.get("APP_ENV", "development").strip().lower()
        secret = os.environ.get("IMAGE_SIGNING_SECRET") or DEFAULT_IMAGE_SECRET
        if app_env == "production" and secret == DEFAULT_IMAGE_SECRET:
            # Secrets only come from the environment; refuse to boot with the sample key.
            raise RuntimeError("IMAGE_SIGNING_SECRET must be set when APP_ENV=production")
        return cls(
            database_url=os.environ.get("DATABASE_URL", cls.database_url),
            redis_url=os.environ.get("REDIS_URL") or None,
            image_signing_secret=secret,
            image_url_base=os.environ.get("IMAGE_URL_BASE", cls.image_url_base),
            app_tz_name=os.environ.get("APP_TZ", cls.app_tz_name),
            default_site_id=os.environ.get("DEFAULT_SITE_ID", cls.default_site_id),
            image_ttl_seconds=int(os.environ.get("IMAGE_TTL_SECONDS", "3600")),
            image_limit=int(os.environ.get("IMAGE_LIMIT", "6")),
            token_pepper=os.environ.get("MEMBER_TOKEN_PEPPER", ""),
            app_env=app_env,
            demo_routes=_as_bool(os.environ.get("DEMO_ROUTES")),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()

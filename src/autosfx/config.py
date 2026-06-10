"""Application configuration & secrets.

Env-driven settings via pydantic-settings. Most keys use the `AUTOSFX_` prefix; the two
Telegram credentials that the self-hosted Bot API *server* also consumes
(`TELEGRAM_API_ID` / `TELEGRAM_API_HASH`) are read under their bare names so a single
`.env` configures both the app and the container.

Every field has a safe default or is optional, so importing config and constructing
`Settings()` never requires secrets — Phase 0 tests run without a populated `.env`.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide configuration, populated from environment / `.env`."""

    model_config = SettingsConfigDict(
        env_prefix="AUTOSFX_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ── Telegram ──────────────────────────────────────────────────────────────
    # API id/hash are shared with the Bot API server container, so they are read
    # without the AUTOSFX_ prefix.
    telegram_api_id: int | None = Field(default=None, validation_alias="TELEGRAM_API_ID")
    telegram_api_hash: str | None = Field(default=None, validation_alias="TELEGRAM_API_HASH")
    bot_token: str | None = None
    bot_api_base_url: str = "http://localhost:8081"

    # ── Redis (job queue) ─────────────────────────────────────────────────────
    redis_url: str = "redis://localhost:6379/0"

    # ── MinIO / S3 (object storage) ───────────────────────────────────────────
    s3_endpoint: str = "localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket: str = "autosfx"
    s3_secure: bool = False

    # ── Providers (optional; unused in Phase 0) ───────────────────────────────
    gemini_api_key: str | None = None
    elevenlabs_api_key: str | None = None

    # ── Input limits (decision #4: ≤~2 min, ≤1080p) ───────────────────────────
    max_duration_seconds: int = 120
    max_resolution_height: int = 1080


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached `Settings` instance for process-wide reuse."""

    return Settings()


__all__ = ["Settings", "get_settings"]

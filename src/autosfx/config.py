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
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_DEFAULT_SFX_GEN_CACHE_DIR = str(Path.home() / ".cache" / "autosfx" / "sfx-gen")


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
    # Gemini model for the PF temporal video captioner (overridable per deployment).
    gemini_model: str = "gemini-2.5-flash"

    # ── Input limits (decision #4: ≤~2 min, ≤1080p) ───────────────────────────
    max_duration_seconds: int = 120
    max_resolution_height: int = 1080
    max_file_size_mb: int = 200

    # ── Queue / worker (Phase 1 transport) ────────────────────────────────────
    queue_namespace: str = "autosfx"
    worker_concurrency: int = Field(default=2, ge=1)
    max_retries: int = Field(default=3, ge=0)
    retry_backoff_seconds: float = Field(default=2.0, ge=0.0)
    progress_min_interval_seconds: float = Field(default=1.0, ge=0.0)

    # ── Per-user rate limiting (ingress) ──────────────────────────────────────
    user_max_concurrent_jobs: int = Field(default=1, ge=1)
    user_rate_limit_per_minute: int = Field(default=3, ge=1)

    # ── Object storage lifecycle ──────────────────────────────────────────────
    object_ttl_days: int = Field(default=1, ge=1)

    # ── Media (ffprobe / ffmpeg) ──────────────────────────────────────────────
    # "local": call the ffmpeg/ffprobe binaries directly (worker image ships them).
    # "docker": wrap each call in `docker run <image>` (host dev with no local ffmpeg).
    ffmpeg_mode: Literal["local", "docker"] = "docker"
    ffmpeg_docker_image: str = "jrottenberg/ffmpeg:6.1-alpine"
    normalize_target_fps: int = Field(default=30, ge=1)

    # ── SFX (render / mapping) ────────────────────────────────────────────────
    # None = the pack bundled with the package (src/autosfx/sfx/assets/pack).
    sfx_pack_dir: str | None = None
    # On-disk cache for generated (ElevenLabs) cues, keyed by prompt+duration hash, so
    # repeated jobs never re-bill the same cue. Persistent (survives reboots) by default.
    sfx_gen_cache_dir: str = _DEFAULT_SFX_GEN_CACHE_DIR


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached `Settings` instance for process-wide reuse."""

    return Settings()


__all__ = ["Settings", "get_settings"]

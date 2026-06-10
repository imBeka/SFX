"""Job + ingest-metadata persistence in Redis.

The frozen `Job` contract has no field for transport-routing data (the Telegram `file_id` the
worker needs to fetch bytes), so that lives in a Phase-1-internal `IngestMeta` persisted
*alongside* the serialized `Job` — keeping the `Job` contract pure while still letting the
worker download lazily. `save()` stamps `updated_at` on every write.

Assumes the Redis client was created with `decode_responses=True` (str in/out).
"""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field
from redis.asyncio import Redis

from autosfx.schemas.job import Job


class IngestMeta(BaseModel):
    """Transport-routing metadata captured at ingress (Phase-1 internal)."""

    model_config = ConfigDict(extra="forbid")

    file_id: str
    file_unique_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    duration_s: int | None = Field(default=None, ge=0)
    width: int | None = Field(default=None, ge=0)
    height: int | None = Field(default=None, ge=0)


class JobStore:
    """Persists `Job` state and `IngestMeta` under a key namespace."""

    def __init__(
        self, redis: Redis, *, namespace: str = "autosfx", ttl_seconds: int | None = None
    ) -> None:
        self._redis = redis
        self._ns = namespace
        self._ttl = ttl_seconds

    def _job_key(self, job_id: str) -> str:
        return f"{self._ns}:job:{job_id}"

    def _meta_key(self, job_id: str) -> str:
        return f"{self._ns}:job:{job_id}:meta"

    async def save(self, job: Job) -> None:
        job.updated_at = datetime.now(UTC)
        await self._redis.set(self._job_key(job.job_id), job.model_dump_json(), ex=self._ttl)

    async def load(self, job_id: str) -> Job | None:
        raw = await self._redis.get(self._job_key(job_id))
        return Job.model_validate_json(raw) if raw else None

    async def save_meta(self, job_id: str, meta: IngestMeta) -> None:
        await self._redis.set(self._meta_key(job_id), meta.model_dump_json(), ex=self._ttl)

    async def load_meta(self, job_id: str) -> IngestMeta | None:
        raw = await self._redis.get(self._meta_key(job_id))
        return IngestMeta.model_validate_json(raw) if raw else None


__all__ = ["IngestMeta", "JobStore"]

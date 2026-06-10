"""Ingest service: validate → rate-limit → persist job → enqueue.

The bot handler stays thin; all admission logic lives here with injected dependencies so it is
unit-testable without aiogram, Redis, or Telegram. Heavy I/O (downloading the actual bytes) is
deferred to the worker, which reads the `IngestMeta` persisted here.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import uuid4

from pydantic import BaseModel, ConfigDict

from autosfx.bot.validation import VideoCandidate, validate_video
from autosfx.config import Settings
from autosfx.errors import ValidationError
from autosfx.logging import get_logger
from autosfx.queue.job_store import IngestMeta, JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.schemas.job import Job, JobStatus

log = get_logger("ingest")


class IngestResult(BaseModel):
    """Outcome of an ingest attempt; `reason` is a user-facing rejection message."""

    model_config = ConfigDict(extra="forbid")

    accepted: bool
    job_id: str | None = None
    reason: str | None = None


class IngestService:
    """Admits a candidate video into the processing queue."""

    def __init__(
        self,
        *,
        queue: JobQueue,
        job_store: JobStore,
        rate_limiter: RateLimiter,
        settings: Settings,
        id_factory: Callable[[], str] = lambda: uuid4().hex,
    ) -> None:
        self._queue = queue
        self._job_store = job_store
        self._rate_limiter = rate_limiter
        self._settings = settings
        self._id_factory = id_factory

    async def handle_video(
        self, *, chat_id: int, user_id: int, candidate: VideoCandidate
    ) -> IngestResult:
        try:
            validate_video(candidate, self._settings)
        except ValidationError as exc:
            log.info("ingest_rejected", user_id=user_id, code=exc.code.value)
            return IngestResult(accepted=False, reason=exc.user_message)

        job_id = self._id_factory()

        reason = await self._rate_limiter.acquire(user_id, job_id)
        if reason is not None:
            log.info("ingest_rate_limited", user_id=user_id)
            return IngestResult(accepted=False, reason=reason)

        job = Job(job_id=job_id, chat_id=chat_id, user_id=user_id, status=JobStatus.QUEUED)
        meta = IngestMeta(
            file_id=candidate.file_id,
            file_unique_id=candidate.file_unique_id,
            file_name=candidate.file_name,
            mime_type=candidate.mime_type,
            size_bytes=candidate.size_bytes,
            duration_s=candidate.duration_s,
            width=candidate.width,
            height=candidate.height,
        )
        await self._job_store.save(job)
        await self._job_store.save_meta(job_id, meta)
        await self._queue.enqueue(job_id)
        log.info("ingest_accepted", user_id=user_id, job_id=job_id)
        return IngestResult(accepted=True, job_id=job_id)


__all__ = ["IngestResult", "IngestService"]

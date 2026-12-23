"""Ingest service: admit valid videos, reject invalid, enforce rate limit."""

from __future__ import annotations

import itertools
from collections.abc import Callable

from autosfx.bot.ingest import IngestService
from autosfx.bot.validation import VideoCandidate
from autosfx.config import Settings
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.schemas.job import JobStatus


def _ids() -> Callable[[], str]:
    counter = itertools.count(1)
    return lambda: f"job{next(counter)}"


def _service(redis, settings: Settings, id_factory: Callable[[], str]) -> IngestService:
    ns = settings.queue_namespace
    return IngestService(
        queue=JobQueue(redis, namespace=ns),
        job_store=JobStore(redis, namespace=ns),
        rate_limiter=RateLimiter(
            redis,
            namespace=ns,
            max_concurrent=settings.user_max_concurrent_jobs,
            per_minute=settings.user_rate_limit_per_minute,
        ),
        settings=settings,
        id_factory=id_factory,
    )


async def test_accepts_and_enqueues(redis, settings: Settings) -> None:
    service = _service(redis, settings, _ids())
    candidate = VideoCandidate(
        file_id="fid", mime_type="video/mp4", size_bytes=1000, duration_s=10, file_name="a.mp4"
    )
    result = await service.handle_video(chat_id=5, user_id=7, candidate=candidate)

    assert result.accepted is True
    assert result.job_id == "job1"

    store = JobStore(redis, namespace=settings.queue_namespace)
    job = await store.load("job1")
    assert job is not None
    assert job.status is JobStatus.QUEUED
    assert job.chat_id == 5
    meta = await store.load_meta("job1")
    assert meta is not None
    assert meta.file_id == "fid"
    assert await JobQueue(redis, namespace=settings.queue_namespace).depth() == 1


async def test_rejects_invalid_without_enqueue(redis, settings: Settings) -> None:
    service = _service(redis, settings, _ids())
    candidate = VideoCandidate(file_id="fid", mime_type="image/png", file_name="x.png")
    result = await service.handle_video(chat_id=5, user_id=7, candidate=candidate)

    assert result.accepted is False
    assert result.reason
    assert await JobQueue(redis, namespace=settings.queue_namespace).depth() == 0


async def test_rate_limited_second_job(redis, settings: Settings) -> None:
    service = _service(redis, settings, _ids())
    candidate = VideoCandidate(file_id="fid", mime_type="video/mp4", size_bytes=10, duration_s=3)

    first = await service.handle_video(chat_id=1, user_id=9, candidate=candidate)
    second = await service.handle_video(chat_id=1, user_id=9, candidate=candidate)

    assert first.accepted is True
    assert second.accepted is False
    assert second.reason
    assert await JobQueue(redis, namespace=settings.queue_namespace).depth() == 1

"""Worker reliability: success acks, retryable requeues, exhausted dead-letters, fatal fails."""

from __future__ import annotations

from autosfx.config import Settings
from autosfx.errors import ErrorCode, MediaError, TransportError
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.schemas.job import Job, JobStatus
from autosfx.worker.worker import Worker


class FakePipeline:
    """Pipeline double that either succeeds or raises a configured error."""

    def __init__(self, exc: Exception | None = None) -> None:
        self._exc = exc
        self.calls: list[str] = []

    async def run(self, job_id: str) -> Job:
        self.calls.append(job_id)
        if self._exc is not None:
            raise self._exc
        return Job(job_id=job_id, status=JobStatus.DONE)


def _worker(redis, settings: Settings, pipeline: FakePipeline, transport) -> Worker:
    ns = settings.queue_namespace
    return Worker(
        queue=JobQueue(redis, namespace=ns),
        job_store=JobStore(redis, namespace=ns),
        rate_limiter=RateLimiter(
            redis,
            namespace=ns,
            max_concurrent=settings.user_max_concurrent_jobs,
            per_minute=settings.user_rate_limit_per_minute,
        ),
        pipeline=pipeline,  # type: ignore[arg-type]
        transport=transport,
        settings=settings,
    )


async def _reserve(redis, settings: Settings, job_id: str) -> None:
    queue = JobQueue(redis, namespace=settings.queue_namespace)
    await queue.enqueue(job_id)
    await queue.reserve(timeout=0.1)  # move into the processing list


async def test_success_acks_and_releases_slot(redis, settings: Settings, fake_transport) -> None:
    ns = settings.queue_namespace
    store = JobStore(redis, namespace=ns)
    limiter = RateLimiter(
        redis,
        namespace=ns,
        max_concurrent=settings.user_max_concurrent_jobs,
        per_minute=settings.user_rate_limit_per_minute,
    )
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    await limiter.acquire(7, "j1")
    await _reserve(redis, settings, "j1")

    await _worker(redis, settings, FakePipeline(), fake_transport)._process("j1")

    queue = JobQueue(redis, namespace=ns)
    assert await queue.processing_count() == 0
    assert await queue.depth() == 0
    assert await limiter.acquire(7, "j2") is None  # slot was released


async def test_retryable_failure_requeues(redis, settings: Settings, fake_transport) -> None:
    ns = settings.queue_namespace
    store = JobStore(redis, namespace=ns)
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    await _reserve(redis, settings, "j1")

    await _worker(redis, settings, FakePipeline(TransportError("net")), fake_transport)._process(
        "j1"
    )

    queue = JobQueue(redis, namespace=ns)
    assert await queue.processing_count() == 0
    assert await queue.depth() == 1
    reloaded = await store.load("j1")
    assert reloaded is not None
    assert reloaded.retries == 1
    assert reloaded.status is JobStatus.QUEUED
    assert reloaded.error_code is ErrorCode.DOWNLOAD_FAILED
    assert fake_transport.messages  # user got a retry note


async def test_exhausted_retries_dead_letter(redis, settings: Settings, fake_transport) -> None:
    ns = settings.queue_namespace
    store = JobStore(redis, namespace=ns)
    await store.save(
        Job(
            job_id="j1", chat_id=5, user_id=7, retries=settings.max_retries, status=JobStatus.QUEUED
        )
    )
    await _reserve(redis, settings, "j1")

    await _worker(redis, settings, FakePipeline(TransportError("net")), fake_transport)._process(
        "j1"
    )

    queue = JobQueue(redis, namespace=ns)
    assert await queue.dead_count() == 1
    assert await queue.processing_count() == 0
    reloaded = await store.load("j1")
    assert reloaded is not None
    assert reloaded.status is JobStatus.DEAD_LETTER


async def test_nonretryable_failure_fails(redis, settings: Settings, fake_transport) -> None:
    ns = settings.queue_namespace
    store = JobStore(redis, namespace=ns)
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    await _reserve(redis, settings, "j1")

    err = MediaError("corrupt", code=ErrorCode.NORMALIZE_FAILED)
    await _worker(redis, settings, FakePipeline(err), fake_transport)._process("j1")

    queue = JobQueue(redis, namespace=ns)
    assert await queue.processing_count() == 0
    assert await queue.dead_count() == 0
    assert await queue.depth() == 0
    reloaded = await store.load("j1")
    assert reloaded is not None
    assert reloaded.status is JobStatus.FAILED
    assert reloaded.error_code is ErrorCode.NORMALIZE_FAILED

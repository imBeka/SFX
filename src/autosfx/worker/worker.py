"""Worker loop: reserve → run pipeline → ack / retry / dead-letter.

Reliability model (P1 acceptance gate):
- A concurrency semaphore caps in-flight jobs (`worker_concurrency`).
- `recover()` runs once at startup to re-queue jobs stranded in `processing` by a crash.
- On failure the `ErrorCode.retryable` flag decides the path: retryable + retries left → requeue
  after a backoff (the user's rate-limit slot is held); retryable + exhausted → `DEAD_LETTER`;
  non-retryable → `FAILED`. Terminal states release the user's slot and notify the chat.
"""

from __future__ import annotations

import asyncio

from redis.exceptions import RedisError

from autosfx.config import Settings
from autosfx.errors import AutoSfxError, ErrorCode
from autosfx.logging import get_logger
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.schemas.job import Job, JobStatus
from autosfx.worker.pipeline import Pipeline
from autosfx.worker.transport import Transport

log = get_logger("worker")


class Worker:
    """Pulls jobs off the queue and runs them under a concurrency cap."""

    def __init__(
        self,
        *,
        queue: JobQueue,
        job_store: JobStore,
        rate_limiter: RateLimiter,
        pipeline: Pipeline,
        transport: Transport,
        settings: Settings,
    ) -> None:
        self._queue = queue
        self._job_store = job_store
        self._rate_limiter = rate_limiter
        self._pipeline = pipeline
        self._transport = transport
        self._settings = settings
        self._sem = asyncio.Semaphore(settings.worker_concurrency)
        self._stop = asyncio.Event()
        self._tasks: set[asyncio.Task[None]] = set()

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        recovered = await self._queue.recover()
        if recovered:
            log.info("recovered_stranded_jobs", count=recovered)

        while not self._stop.is_set():
            await self._sem.acquire()
            if self._stop.is_set():
                self._sem.release()
                break
            try:
                job_id = await self._queue.reserve(timeout=5.0)
            except RedisError as exc:
                # Transient Redis issue (e.g. restart): back off and retry, don't crash.
                self._sem.release()
                log.warning("queue_reserve_error", error=str(exc))
                await asyncio.sleep(1.0)
                continue
            if job_id is None:
                self._sem.release()
                continue
            task = asyncio.create_task(self._process(job_id))
            self._tasks.add(task)
            task.add_done_callback(self._task_done)

        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    def _task_done(self, task: asyncio.Task[None]) -> None:
        self._tasks.discard(task)
        self._sem.release()

    async def _process(self, job_id: str) -> None:
        log.info("job_started", job_id=job_id)
        try:
            await self._pipeline.run(job_id)
        except AutoSfxError as exc:
            await self._handle_failure(job_id, exc)
            return
        except Exception as exc:
            log.error(
                "job_crashed",
                job_id=job_id,
                error=str(exc),
                error_type=type(exc).__name__,
                exc_info=True,
            )
            await self._handle_failure(
                job_id, AutoSfxError(str(exc), code=ErrorCode.INTERNAL, retryable=False)
            )
            return

        await self._queue.ack(job_id)
        job = await self._job_store.load(job_id)
        if job is not None:
            await self._release(job)
        log.info("job_done", job_id=job_id)

    async def _handle_failure(self, job_id: str, exc: AutoSfxError) -> None:
        job = await self._job_store.load(job_id)
        if job is None:
            await self._queue.ack(job_id)
            log.warning("failed_job_missing_state", job_id=job_id, code=exc.code.value)
            return

        job.error_code = exc.code
        job.error_message = exc.user_message

        if exc.retryable and job.retries < self._settings.max_retries:
            job.retries += 1
            job.status = JobStatus.QUEUED
            await self._job_store.save(job)
            await asyncio.sleep(self._settings.retry_backoff_seconds)
            await self._queue.requeue(job_id)
            log.info("job_retry", job_id=job_id, retries=job.retries, code=exc.code.value)
            await self._notify(
                job, f"⚠️ Hit a snag — retrying ({job.retries}/{self._settings.max_retries})…"
            )
            return

        if exc.retryable:
            job.status = JobStatus.DEAD_LETTER
            await self._job_store.save(job)
            await self._queue.dead_letter(job_id)
            log.error("job_dead_letter", job_id=job_id, code=exc.code.value)
        else:
            job.status = JobStatus.FAILED
            await self._job_store.save(job)
            await self._queue.ack(job_id)
            log.error("job_failed", job_id=job_id, code=exc.code.value)

        await self._notify(job, f"❌ {exc.user_message}")
        await self._release(job)

    async def _release(self, job: Job) -> None:
        if job.user_id is not None:
            await self._rate_limiter.release(job.user_id, job.job_id)

    async def _notify(self, job: Job, text: str) -> None:
        if job.chat_id is None:
            return
        try:
            await self._transport.send_message(job.chat_id, text)
        except Exception as exc:
            log.debug("notify_failed", job_id=job.job_id, error=str(exc))


__all__ = ["Worker"]

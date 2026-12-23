"""Worker application wiring + entrypoint.

Builds the object store, Redis queue/state, ffmpeg runner, and Telegram transport, then runs the
`Worker` loop until SIGINT/SIGTERM. Run with `python -m autosfx.worker`.
"""

from __future__ import annotations

import asyncio
import contextlib
import signal

from redis.asyncio import Redis

from autosfx.bot.app import build_bot
from autosfx.config import get_settings
from autosfx.logging import configure_logging, get_logger
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.storage.object_store import MinioObjectStore
from autosfx.worker.pipeline import Pipeline
from autosfx.worker.transport import AiogramTransport
from autosfx.worker.worker import Worker

log = get_logger("worker")


async def main() -> None:
    settings = get_settings()
    configure_logging(json_output=True)

    bot = build_bot(settings)
    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)

    storage = MinioObjectStore.from_settings(settings)
    await storage.ensure_ready()

    ns = settings.queue_namespace
    ttl_seconds = settings.object_ttl_days * 86_400
    job_store = JobStore(redis, namespace=ns, ttl_seconds=ttl_seconds)
    queue = JobQueue(redis, namespace=ns)
    rate_limiter = RateLimiter(
        redis,
        namespace=ns,
        max_concurrent=settings.user_max_concurrent_jobs,
        per_minute=settings.user_rate_limit_per_minute,
    )
    transport = AiogramTransport(bot)
    pipeline = Pipeline(
        storage=storage,
        job_store=job_store,
        runner=FfmpegRunner.from_settings(settings),
        transport=transport,
        settings=settings,
    )
    worker = Worker(
        queue=queue,
        job_store=job_store,
        rate_limiter=rate_limiter,
        pipeline=pipeline,
        transport=transport,
        settings=settings,
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # add_signal_handler unsupported on Windows
            loop.add_signal_handler(sig, worker.stop)

    log.info(
        "worker_starting",
        concurrency=settings.worker_concurrency,
        ffmpeg_mode=settings.ffmpeg_mode,
    )
    try:
        await worker.run()
    finally:
        await bot.session.close()
        await redis.aclose()


def run() -> None:
    asyncio.run(main())


__all__ = ["main", "run"]

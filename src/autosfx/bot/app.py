"""Bot application wiring + polling entrypoint.

Connects aiogram to the **self-hosted** Bot API server (roadmap C1) via a custom
`TelegramAPIServer` in local mode, builds an `IngestService` over Redis, and starts long
polling. Run with `python -m autosfx.bot`.
"""

from __future__ import annotations

import asyncio

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from redis.asyncio import Redis

from autosfx.bot.handlers import build_router
from autosfx.bot.ingest import IngestService
from autosfx.config import Settings, get_settings
from autosfx.logging import configure_logging, get_logger
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue

log = get_logger("bot")


def build_bot(settings: Settings) -> Bot:
    if not settings.bot_token:
        raise RuntimeError("AUTOSFX_BOT_TOKEN is not set (get one from @BotFather).")
    session = AiohttpSession(
        api=TelegramAPIServer.from_base(settings.bot_api_base_url, is_local=True)
    )
    return Bot(token=settings.bot_token, session=session)


def build_ingest(settings: Settings, redis: Redis) -> IngestService:
    ttl_seconds = settings.object_ttl_days * 86_400
    return IngestService(
        queue=JobQueue(redis, namespace=settings.queue_namespace),
        job_store=JobStore(redis, namespace=settings.queue_namespace, ttl_seconds=ttl_seconds),
        rate_limiter=RateLimiter(
            redis,
            namespace=settings.queue_namespace,
            max_concurrent=settings.user_max_concurrent_jobs,
            per_minute=settings.user_rate_limit_per_minute,
        ),
        settings=settings,
    )


async def main() -> None:
    settings = get_settings()
    configure_logging(json_output=True)

    bot = build_bot(settings)
    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    ingest = build_ingest(settings, redis)

    dp = Dispatcher()
    dp.include_router(build_router(ingest))

    log.info("bot_starting", bot_api=settings.bot_api_base_url)
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await redis.aclose()


def run() -> None:
    asyncio.run(main())


__all__ = ["build_bot", "build_ingest", "main", "run"]

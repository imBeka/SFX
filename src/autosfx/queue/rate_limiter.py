"""Per-user ingress rate limiting.

Two independent guards (roadmap P1: "per-user rate limit"):
- **Concurrency** — a Redis set of the user's in-flight job ids; capped at
  `user_max_concurrent_jobs`. The worker calls `release()` when a job reaches a terminal state.
- **Throughput** — a fixed ~60s window counter capped at `user_rate_limit_per_minute`.

`acquire()` returns `None` when the job is admitted, or a friendly reason string when rejected
(so the bot can reply without inventing an error code outside the frozen taxonomy).

Assumes the Redis client was created with `decode_responses=True`.
"""

from __future__ import annotations

from redis.asyncio import Redis

_WINDOW_SECONDS = 60
_ACTIVE_SET_TTL_SECONDS = 3600  # safety: never permanently strand a user's slot

_CONCURRENT_MSG = "You already have a video being processed. Please wait for it to finish."
_RATE_MSG = "You're sending videos too quickly. Please wait a minute and try again."


class RateLimiter:
    """Concurrency + throughput limiter keyed by Telegram user id."""

    def __init__(
        self,
        redis: Redis,
        *,
        namespace: str = "autosfx",
        max_concurrent: int = 1,
        per_minute: int = 3,
    ) -> None:
        self._redis = redis
        self._ns = namespace
        self._max_concurrent = max_concurrent
        self._per_minute = per_minute

    def _active_key(self, user_id: int) -> str:
        return f"{self._ns}:active:user:{user_id}"

    def _rate_key(self, user_id: int) -> str:
        return f"{self._ns}:rl:user:{user_id}"

    async def acquire(self, user_id: int, job_id: str) -> str | None:
        """Admit a job for `user_id`, or return a friendly rejection reason."""

        active_key = self._active_key(user_id)
        if await self._redis.scard(active_key) >= self._max_concurrent:
            return _CONCURRENT_MSG

        rate_key = self._rate_key(user_id)
        count = await self._redis.incr(rate_key)
        if count == 1:
            await self._redis.expire(rate_key, _WINDOW_SECONDS)
        if count > self._per_minute:
            await self._redis.decr(rate_key)  # don't let a rejected attempt consume the window
            return _RATE_MSG

        await self._redis.sadd(active_key, job_id)
        await self._redis.expire(active_key, _ACTIVE_SET_TTL_SECONDS)
        return None

    async def release(self, user_id: int, job_id: str) -> None:
        """Free a user's concurrency slot (called when a job reaches a terminal state)."""

        await self._redis.srem(self._active_key(user_id), job_id)


__all__ = ["RateLimiter"]

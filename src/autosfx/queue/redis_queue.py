"""Reliable Redis job queue.

A job id moves `queued → processing` on `reserve()` (atomically, via `BLMOVE`) and only leaves
`processing` on `ack()`, `requeue()`, or `dead_letter()`. If the worker crashes mid-job the id
is stranded in `processing`; `recover()` (run at worker startup) moves those back to `queued`,
which is what lets jobs survive a worker restart (P1 acceptance gate).

Assumes the Redis client was created with `decode_responses=True` (str job ids).
"""

from __future__ import annotations

from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError


class JobQueue:
    """List-based at-least-once queue with a processing list and a dead-letter list."""

    def __init__(self, redis: Redis, *, namespace: str = "autosfx") -> None:
        self._redis = redis
        self._queued = f"{namespace}:jobs:queued"
        self._processing = f"{namespace}:jobs:processing"
        self._dead = f"{namespace}:jobs:dead"

    async def enqueue(self, job_id: str) -> None:
        await self._redis.lpush(self._queued, job_id)

    async def reserve(self, *, timeout: float = 5.0) -> str | None:
        """Block up to `timeout`s for a job, moving it to `processing`. None if idle.

        On some redis-py/server combinations a blocking pop that elapses with no job arrives as
        a `redis.TimeoutError` (the client read deadline equals the server block window) rather
        than a nil reply; either way it means "nothing available right now", so we map it to None.
        """

        try:
            return await self._redis.blmove(
                self._queued, self._processing, timeout, src="RIGHT", dest="LEFT"
            )
        except RedisTimeoutError:
            return None

    async def ack(self, job_id: str) -> None:
        """Remove a completed job from the processing list."""

        await self._redis.lrem(self._processing, 0, job_id)

    async def requeue(self, job_id: str) -> None:
        """Move a job from processing back to the queue (retry)."""

        await self._redis.lrem(self._processing, 0, job_id)
        await self._redis.lpush(self._queued, job_id)

    async def dead_letter(self, job_id: str) -> None:
        """Move a permanently failed job from processing to the dead-letter list."""

        await self._redis.lrem(self._processing, 0, job_id)
        await self._redis.lpush(self._dead, job_id)

    async def recover(self) -> int:
        """Re-queue every job stranded in `processing` (worker-crash recovery). Returns count."""

        moved = 0
        while await self._redis.lmove(self._processing, self._queued, "LEFT", "RIGHT") is not None:
            moved += 1
        return moved

    async def depth(self) -> int:
        return int(await self._redis.llen(self._queued))

    async def processing_count(self) -> int:
        return int(await self._redis.llen(self._processing))

    async def dead_count(self) -> int:
        return int(await self._redis.llen(self._dead))


__all__ = ["JobQueue"]

"""Per-user concurrency + throughput limiting."""

from __future__ import annotations

from autosfx.queue.rate_limiter import RateLimiter


async def test_admits_under_limits(redis) -> None:
    limiter = RateLimiter(redis, max_concurrent=1, per_minute=3)
    assert await limiter.acquire(1, "j1") is None


async def test_blocks_when_concurrency_exceeded(redis) -> None:
    limiter = RateLimiter(redis, max_concurrent=1, per_minute=10)
    assert await limiter.acquire(1, "j1") is None
    assert await limiter.acquire(1, "j2") is not None


async def test_release_frees_slot(redis) -> None:
    limiter = RateLimiter(redis, max_concurrent=1, per_minute=10)
    await limiter.acquire(1, "j1")
    assert await limiter.acquire(1, "j2") is not None
    await limiter.release(1, "j1")
    assert await limiter.acquire(1, "j2") is None


async def test_blocks_when_rate_exceeded(redis) -> None:
    limiter = RateLimiter(redis, max_concurrent=10, per_minute=2)
    assert await limiter.acquire(1, "j1") is None
    await limiter.release(1, "j1")
    assert await limiter.acquire(1, "j2") is None
    await limiter.release(1, "j2")
    assert await limiter.acquire(1, "j3") is not None  # 3rd within the window is blocked


async def test_limits_are_per_user(redis) -> None:
    limiter = RateLimiter(redis, max_concurrent=1, per_minute=1)
    assert await limiter.acquire(1, "a") is None
    assert await limiter.acquire(2, "b") is None  # a different user is unaffected

"""Reliable queue semantics: reserve/ack/requeue/dead-letter + crash recovery."""

from __future__ import annotations

from autosfx.queue.redis_queue import JobQueue


async def test_enqueue_reserve_ack(queue: JobQueue) -> None:
    await queue.enqueue("j1")
    assert await queue.depth() == 1
    assert await queue.reserve(timeout=0.1) == "j1"
    assert await queue.depth() == 0
    assert await queue.processing_count() == 1
    await queue.ack("j1")
    assert await queue.processing_count() == 0


async def test_reserve_is_fifo(queue: JobQueue) -> None:
    await queue.enqueue("a")
    await queue.enqueue("b")
    assert await queue.reserve(timeout=0.1) == "a"
    assert await queue.reserve(timeout=0.1) == "b"


async def test_reserve_timeout_returns_none(queue: JobQueue) -> None:
    assert await queue.reserve(timeout=0.05) is None


async def test_requeue_moves_back_to_queue(queue: JobQueue) -> None:
    await queue.enqueue("j")
    await queue.reserve(timeout=0.1)
    await queue.requeue("j")
    assert await queue.processing_count() == 0
    assert await queue.depth() == 1


async def test_dead_letter(queue: JobQueue) -> None:
    await queue.enqueue("j")
    await queue.reserve(timeout=0.1)
    await queue.dead_letter("j")
    assert await queue.processing_count() == 0
    assert await queue.dead_count() == 1


async def test_recover_requeues_stranded_jobs(queue: JobQueue) -> None:
    await queue.enqueue("j1")
    await queue.enqueue("j2")
    await queue.reserve(timeout=0.1)
    await queue.reserve(timeout=0.1)
    assert await queue.processing_count() == 2  # simulate a crash mid-job

    moved = await queue.recover()
    assert moved == 2
    assert await queue.processing_count() == 0
    assert await queue.depth() == 2

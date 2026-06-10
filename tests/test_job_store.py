"""Job + ingest-metadata persistence round-trips."""

from __future__ import annotations

from autosfx.queue.job_store import IngestMeta, JobStore
from autosfx.schemas.job import Job, JobStatus


async def test_save_and_load_job(redis) -> None:
    store = JobStore(redis)
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    loaded = await store.load("j1")
    assert loaded is not None
    assert loaded.job_id == "j1"
    assert loaded.chat_id == 5
    assert loaded.status is JobStatus.QUEUED


async def test_load_missing_returns_none(redis) -> None:
    assert await JobStore(redis).load("nope") is None


async def test_save_bumps_updated_at(redis) -> None:
    store = JobStore(redis)
    job = Job(job_id="j1")
    created = job.updated_at
    await store.save(job)
    assert job.updated_at >= created


async def test_meta_round_trip(redis) -> None:
    store = JobStore(redis)
    meta = IngestMeta(
        file_id="fid", file_name="a.mp4", mime_type="video/mp4", size_bytes=10, duration_s=3
    )
    await store.save_meta("j1", meta)
    loaded = await store.load_meta("j1")
    assert loaded is not None
    assert loaded.file_id == "fid"
    assert loaded.duration_s == 3


async def test_ttl_is_applied_when_configured(redis) -> None:
    store = JobStore(redis, ttl_seconds=3600)
    await store.save(Job(job_id="j1"))
    assert await redis.ttl("autosfx:job:j1") > 0

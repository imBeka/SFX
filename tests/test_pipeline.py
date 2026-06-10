"""Pipeline state machine: full happy path + failure propagation (no ffmpeg/Telegram)."""

from __future__ import annotations

import pytest

from autosfx.config import Settings
from autosfx.errors import ErrorCode, MediaError
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.queue.job_store import IngestMeta, JobStore
from autosfx.schemas.job import Job, JobStatus
from autosfx.worker.pipeline import Pipeline


async def test_happy_path_walks_to_done(
    redis, settings: Settings, fake_storage, fake_transport, normalize_fn
) -> None:
    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    await store.save_meta(
        "j1", IngestMeta(file_id="fid", file_name="clip.mp4", mime_type="video/mp4")
    )

    pipeline = Pipeline(
        storage=fake_storage,
        job_store=store,
        runner=FfmpegRunner(mode="local"),
        transport=fake_transport,
        settings=settings,
        stub_delay=0.0,
        normalize_fn=normalize_fn,
    )
    job = await pipeline.run("j1")

    assert job.status is JobStatus.DONE
    reloaded = await store.load("j1")
    assert reloaded is not None
    assert reloaded.status is JobStatus.DONE
    assert reloaded.source_input is not None
    assert reloaded.source_input.storage_key.startswith("sources/")
    assert reloaded.normalized_input is not None
    assert reloaded.normalized_input.storage_key.startswith("normalized/")
    assert reloaded.normalized_input.duration_ms == 3000

    assert len(fake_transport.sent_videos) == 1
    chat_id, _path, caption = fake_transport.sent_videos[0]
    assert chat_id == 5
    assert caption
    assert fake_transport.messages  # initial progress message was sent


async def test_normalize_failure_propagates(
    redis, settings: Settings, fake_storage, fake_transport
) -> None:
    async def boom(runner, src, dst, *, fps):
        raise MediaError("bad encode", code=ErrorCode.NORMALIZE_FAILED)

    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j2", chat_id=5, user_id=7))
    await store.save_meta("j2", IngestMeta(file_id="fid"))

    pipeline = Pipeline(
        storage=fake_storage,
        job_store=store,
        runner=FfmpegRunner(mode="local"),
        transport=fake_transport,
        settings=settings,
        stub_delay=0.0,
        normalize_fn=boom,
    )
    with pytest.raises(MediaError) as exc:
        await pipeline.run("j2")
    assert exc.value.code is ErrorCode.NORMALIZE_FAILED

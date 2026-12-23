"""Pipeline state machine: full happy path + failure propagation (no ffmpeg/Telegram/keys).

Detection and render are injected as fakes (the same seam `normalize_fn` uses), so these tests
exercise the DETECTING → RENDERING → store-outputs → DELIVERING wiring without opencv, ffmpeg,
or any provider network calls.
"""

from __future__ import annotations

import os

import pytest

from autosfx.config import Settings
from autosfx.errors import ErrorCode, MediaError, RenderError
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.queue.job_store import IngestMeta, JobStore
from autosfx.render import RenderResult
from autosfx.render.timeline import PlacedCue
from autosfx.schemas.event import (
    DetectorSource,
    Event,
    EventFamily,
    EventType,
)
from autosfx.schemas.job import Job, JobStatus, OutputKind
from autosfx.schemas.license import AssetProvenance, LicenseInfo, LicenseSource
from autosfx.worker.pipeline import Pipeline

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="bundled pack")


def _detected_events() -> list[Event]:
    """One symbolic UI event + one diegetic Foley event (both detection paths)."""

    return [
        Event(
            event_type=EventType.SCENE_TRANSITION,
            frame_idx=10,
            pts_ms=333,
            confidence=0.9,
            detector_source=DetectorSource.SCENE_DETECT,
        ),
        Event(
            event_type=EventType.FOLEY,
            event_family=EventFamily.DIEGETIC,
            frame_idx=30,
            pts_ms=1000,
            end_frame_idx=60,
            end_pts_ms=2000,
            taxonomy_tag="water_pour",
            description="liquid pouring",
            confidence=0.8,
            detector_source=DetectorSource.VLM_CAPTION,
        ),
    ]


async def _fake_detect(video_path, *, settings, fps):
    return _detected_events()


def _make_fake_render(cue_count: int = 2):
    async def _fake_render(video_path, *, events, settings, runner, out_dir, video_info, profile):
        os.makedirs(out_dir, exist_ok=True)
        combined = os.path.join(out_dir, "combined.mp4")
        full_mix = os.path.join(out_dir, "full_mix.m4a")
        sfx_stem = os.path.join(out_dir, "sfx_stem.m4a")
        for path, blob in (
            (combined, b"COMBINED"),
            (full_mix, b"FULLMIX"),
            (sfx_stem, b"SFXSTEM"),
        ):
            with open(path, "wb") as fh:
                fh.write(blob)
        cues = [
            PlacedCue(
                onset_ms=333 + i * 100,
                duration_ms=200,
                source_path="/pack/whoosh.wav",
                event_index=i,
                event_type=EventType.SCENE_TRANSITION,
                event_family=EventFamily.SYMBOLIC,
            )
            for i in range(cue_count)
        ]
        provenance = [
            AssetProvenance(
                asset_ref="/pack/whoosh.wav",
                provider=LicenseSource.LOCAL_PACK,
                license=_LICENSE,
                event_index=0,
            )
        ]
        return RenderResult(
            combined_path=combined,
            full_mix_path=full_mix,
            sfx_stem_path=sfx_stem,
            provenance=provenance,
            cues=cues,
            skipped_event_indices=[],
        )

    return _fake_render


def _pipeline(store, settings, fake_storage, fake_transport, normalize_fn, **overrides):
    return Pipeline(
        storage=fake_storage,
        job_store=store,
        runner=FfmpegRunner(mode="local"),
        transport=fake_transport,
        settings=settings,
        stub_delay=0.0,
        normalize_fn=normalize_fn,
        detect_fn=overrides.get("detect_fn", _fake_detect),
        render_fn=overrides.get("render_fn", _make_fake_render()),
    )


async def test_happy_path_walks_to_done(
    redis, settings: Settings, fake_storage, fake_transport, normalize_fn
) -> None:
    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j1", chat_id=5, user_id=7, status=JobStatus.QUEUED))
    await store.save_meta(
        "j1", IngestMeta(file_id="fid", file_name="clip.mp4", mime_type="video/mp4")
    )

    pipeline = _pipeline(store, settings, fake_storage, fake_transport, normalize_fn)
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

    # All three render outputs stored + provenance recorded.
    assert {o.kind for o in reloaded.outputs} == {
        OutputKind.COMBINED,
        OutputKind.FULL_MIX_AUDIO,
        OutputKind.SFX_STEM,
    }
    assert all(o.media.storage_key.startswith("outputs/j1/") for o in reloaded.outputs)
    assert all(o.licenses == [_LICENSE] for o in reloaded.outputs)
    assert reloaded.provenance and reloaded.provenance[0].provider is LicenseSource.LOCAL_PACK

    # The combined (sound-effected) video was delivered — not the normalized placeholder.
    assert len(fake_transport.sent_videos) == 1
    chat_id, sent_path, caption = fake_transport.sent_videos[0]
    assert chat_id == 5
    assert sent_path.endswith("combined.mp4")
    assert "2 sound effects" in caption
    assert fake_transport.messages  # initial progress message was sent


async def test_zero_cue_caption(
    redis, settings: Settings, fake_storage, fake_transport, normalize_fn
) -> None:
    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j0", chat_id=5))
    await store.save_meta("j0", IngestMeta(file_id="fid"))

    pipeline = _pipeline(
        store,
        settings,
        fake_storage,
        fake_transport,
        normalize_fn,
        render_fn=_make_fake_render(cue_count=0),
    )
    await pipeline.run("j0")

    _chat, _path, caption = fake_transport.sent_videos[0]
    assert "no sound effects" in caption


async def test_normalize_failure_propagates(
    redis, settings: Settings, fake_storage, fake_transport
) -> None:
    async def boom(runner, src, dst, *, fps):
        raise MediaError("bad encode", code=ErrorCode.NORMALIZE_FAILED)

    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j2", chat_id=5, user_id=7))
    await store.save_meta("j2", IngestMeta(file_id="fid"))

    pipeline = _pipeline(store, settings, fake_storage, fake_transport, boom)
    with pytest.raises(MediaError) as exc:
        await pipeline.run("j2")
    assert exc.value.code is ErrorCode.NORMALIZE_FAILED


async def test_detect_failure_propagates(
    redis, settings: Settings, fake_storage, fake_transport, normalize_fn
) -> None:
    async def boom_detect(video_path, *, settings, fps):
        raise MediaError("opencv blew up", code=ErrorCode.DETECTION_FAILED)

    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j3", chat_id=5))
    await store.save_meta("j3", IngestMeta(file_id="fid"))

    pipeline = _pipeline(
        store, settings, fake_storage, fake_transport, normalize_fn, detect_fn=boom_detect
    )
    with pytest.raises(MediaError) as exc:
        await pipeline.run("j3")
    assert exc.value.code is ErrorCode.DETECTION_FAILED
    assert not fake_transport.sent_videos


async def test_render_failure_propagates(
    redis, settings: Settings, fake_storage, fake_transport, normalize_fn
) -> None:
    async def boom_render(video_path, *, events, settings, runner, out_dir, video_info, profile):
        raise RenderError("ffmpeg exploded")

    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="j4", chat_id=5))
    await store.save_meta("j4", IngestMeta(file_id="fid"))

    pipeline = _pipeline(
        store, settings, fake_storage, fake_transport, normalize_fn, render_fn=boom_render
    )
    with pytest.raises(RenderError):
        await pipeline.run("j4")
    assert not fake_transport.sent_videos

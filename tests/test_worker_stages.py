"""Detection/render stage wiring (P4) — provider construction + Foley gating (no network).

These tests monkeypatch the heavy collaborators (`detect_events_async`, `detect_foley_events`,
`render`) at the `stages` module boundary, so they verify the *wiring* — when Foley runs, how a
captioner outage degrades, and which SFX provider render receives — without touching opencv,
ffmpeg, Gemini, or ElevenLabs.
"""

from __future__ import annotations

import pytest

from autosfx.config import Settings
from autosfx.detect.types import DetectionResult, MotionCurve, Shot
from autosfx.errors import ErrorCode, ProviderError
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.sfx.routing import RoutingSfxProvider
from autosfx.worker import stages


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


def _cv_event() -> Event:
    return Event(
        event_type=EventType.SCENE_TRANSITION,
        frame_idx=10,
        pts_ms=333,
        confidence=0.9,
        detector_source=DetectorSource.SCENE_DETECT,
    )


def _foley_event() -> Event:
    return Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=30,
        pts_ms=1000,
        end_frame_idx=60,
        end_pts_ms=2000,
        taxonomy_tag="water_pour",
        confidence=0.8,
        detector_source=DetectorSource.VLM_CAPTION,
    )


def _detection_result() -> DetectionResult:
    return DetectionResult(
        events=[_cv_event()],
        shots=[Shot(start_frame=0, end_frame=90, start_ms=0, end_ms=3000)],
        motion=MotionCurve(intensities=[0.0] * 90, peak_frames=[30]),
    )


async def test_detect_stage_no_key_skips_foley(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_detect(video_path):
        return _detection_result()

    called = False

    async def fake_foley(*args, **kwargs):
        nonlocal called
        called = True
        return [_foley_event()]

    monkeypatch.setattr(stages, "detect_events_async", fake_detect)
    monkeypatch.setattr(stages, "detect_foley_events", fake_foley)

    events = await stages.detect_stage("/v.mp4", settings=_settings(gemini_api_key=None), fps=30.0)

    assert [e.event_type for e in events] == [EventType.SCENE_TRANSITION]
    assert called is False  # Foley pass never invoked without a key


async def test_detect_stage_with_key_merges_foley(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    async def fake_detect(video_path):
        return _detection_result()

    async def fake_foley(video_path, *, shots, motion, provider, fps):
        captured["fps"] = fps
        captured["shots"] = shots
        return [_foley_event()]

    monkeypatch.setattr(stages, "detect_events_async", fake_detect)
    monkeypatch.setattr(stages, "detect_foley_events", fake_foley)

    events = await stages.detect_stage("/v.mp4", settings=_settings(gemini_api_key="k"), fps=30.0)

    assert [e.event_type for e in events] == [EventType.SCENE_TRANSITION, EventType.FOLEY]
    assert captured["fps"] == 30.0
    assert len(captured["shots"]) == 1  # shared P2 artifact handed to Foley


async def test_detect_stage_foley_outage_degrades_to_cv(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_detect(video_path):
        return _detection_result()

    async def boom_foley(*args, **kwargs):
        raise ProviderError("gemini down", code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=True)

    monkeypatch.setattr(stages, "detect_events_async", fake_detect)
    monkeypatch.setattr(stages, "detect_foley_events", boom_foley)

    events = await stages.detect_stage("/v.mp4", settings=_settings(gemini_api_key="k"), fps=30.0)

    assert [e.event_type for e in events] == [EventType.SCENE_TRANSITION]  # no raise


async def test_render_stage_builds_library_only_router(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    async def fake_render(**kwargs):
        captured.update(kwargs)
        return "sentinel"

    monkeypatch.setattr(stages, "render", fake_render)

    result = await stages.render_stage(
        "/v.mp4",
        events=[_cv_event()],
        settings=_settings(elevenlabs_api_key=None),
        runner=object(),
        out_dir="/tmp/out",
        video_info=None,
        profile="full",
    )

    assert result == "sentinel"
    provider = captured["provider"]
    assert isinstance(provider, RoutingSfxProvider)
    assert provider._generator is None  # no key → pure library
    assert captured["profile"].name == "full"  # requested profile resolved

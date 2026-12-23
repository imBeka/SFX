"""Foley engine — segment building, caption→event mapping, onset snap, dedupe (no network)."""

from __future__ import annotations

import itertools

import pytest

from autosfx.detect.types import MotionCurve, Shot
from autosfx.errors import ErrorCode, ProviderError
from autosfx.foley.engine import FoleyConfig, _bucket, _build_segments, detect_foley_events
from autosfx.interfaces.vision_provider import (
    CaptionEvent,
    FrameWindow,
    StubVisionProvider,
    VideoSegmentRef,
    VisionProvider,
    VisionResult,
)
from autosfx.schemas.event import DetectorSource, EventFamily, EventType

FPS = 30.0


class ScriptedVisionProvider(VisionProvider):
    """Returns canned captions keyed by segment start_ms; optionally raises for some starts."""

    name = "scripted"

    def __init__(
        self, by_start: dict[int, list[CaptionEvent]], *, errors: set[int] | None = None
    ) -> None:
        self._by_start = by_start
        self._errors = errors or set()
        self.segments_seen: list[tuple[int, int]] = []

    async def caption_segment(self, segment: VideoSegmentRef, prompt: str) -> list[CaptionEvent]:
        self.segments_seen.append((segment.start_ms, segment.end_ms))
        if segment.start_ms in self._errors:
            raise ProviderError("boom", code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=True)
        return list(self._by_start.get(segment.start_ms, []))

    async def classify(
        self, frame: str, before_after_window: FrameWindow | None, prompt: str
    ) -> VisionResult:
        return VisionResult(label="x", confidence=0.0)


def _motion(
    n_frames: int = 301, *, peaks=(), intensity_at: dict[int, float] | None = None
) -> MotionCurve:
    intensities = [0.0] * n_frames
    for frame, value in (intensity_at or {}).items():
        intensities[frame] = value
    return MotionCurve(intensities=intensities, peak_frames=list(peaks))


def _cap(tag: str, start: int, end: int, conf: float = 0.9, desc: str = "d") -> CaptionEvent:
    return CaptionEvent(
        taxonomy_tag=tag, start_ms=start, end_ms=end, description=desc, confidence=conf
    )


def _shot(start_frame: int, end_frame: int) -> Shot:
    return Shot(
        start_frame=start_frame,
        end_frame=end_frame,
        start_ms=round(start_frame / FPS * 1000),
        end_ms=round(end_frame / FPS * 1000),
    )


# ── segment building (pure) ─────────────────────────────────────────────────────
def test_tiny_shots_merge_to_min_segment() -> None:
    shots = [_shot(i * 9, (i + 1) * 9) for i in range(4)]  # ~300 ms each
    segments = _build_segments(shots, video_end_ms=1200, config=FoleyConfig())
    assert len(segments) == 1


def test_segments_capped_and_bucketed() -> None:
    shots = [_shot(i * 30, (i + 1) * 30) for i in range(20)]  # 20 one-second shots
    segments = _build_segments(shots, video_end_ms=20_000, config=FoleyConfig(max_segments=12))
    assert 1 <= len(segments) <= 12  # capped to the request budget
    assert segments[0][0] == 0  # full coverage, contiguous unions
    assert segments[-1][1] == 20_000
    for prev, nxt in itertools.pairwise(segments):
        assert prev[1] == nxt[0]


def test_empty_shots_yield_single_full_video_segment() -> None:
    segments = _build_segments([], video_end_ms=8000, config=FoleyConfig())
    assert segments == [(0, 8000)]


def test_bucket_unions_contiguously() -> None:
    segs = [(0, 1000), (1000, 2000), (2000, 3000), (3000, 4000)]
    assert _bucket(segs, 2) == [(0, 2000), (2000, 4000)]


# ── caption → event ─────────────────────────────────────────────────────────────
async def test_caption_becomes_diegetic_event_with_frame_math() -> None:
    provider = ScriptedVisionProvider({0: [_cap("Pouring Liquid", 1000, 3000)]})
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=_motion(), provider=provider, fps=FPS
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.event_type is EventType.FOLEY
    assert ev.event_family is EventFamily.DIEGETIC
    assert ev.detector_source is DetectorSource.VLM_CAPTION
    assert ev.taxonomy_tag == "water_pour"  # normalized from "Pouring Liquid"
    assert ev.frame_idx == 30 and ev.pts_ms == 1000
    assert ev.end_frame_idx == 90 and ev.end_pts_ms == 3000


async def test_low_confidence_and_short_captions_dropped() -> None:
    provider = ScriptedVisionProvider(
        {0: [_cap("impact", 1000, 3000, conf=0.3), _cap("impact", 1000, 1100)]}
    )
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=_motion(), provider=provider, fps=FPS
    )
    assert events == []


async def test_onset_snaps_to_nearby_peak_and_reads_intensity() -> None:
    motion = _motion(peaks=[33], intensity_at={33: 0.8})
    provider = ScriptedVisionProvider({0: [_cap("impact", 1000, 3000)]})
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=motion, provider=provider, fps=FPS
    )
    ev = events[0]
    assert ev.frame_idx == 33
    assert ev.pts_ms == 1100  # round(33/30*1000)
    assert ev.intensity == pytest.approx(0.8)


async def test_onset_does_not_snap_to_distant_peak() -> None:
    motion = _motion(peaks=[48])  # 1600 ms, 400 ms from the 2000 ms onset
    provider = ScriptedVisionProvider({0: [_cap("impact", 2000, 3000)]})
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=motion, provider=provider, fps=FPS
    )
    assert events[0].frame_idx == 60 and events[0].pts_ms == 2000


async def test_snap_never_inverts_interval() -> None:
    # Peak at 1100 ms is within tolerance but not before end-min_event (1300-200=1100) → no snap.
    motion = _motion(peaks=[33])
    provider = ScriptedVisionProvider({0: [_cap("impact", 1000, 1300)]})
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=motion, provider=provider, fps=FPS
    )
    assert events[0].pts_ms == 1000


async def test_interval_clamped_to_video_end() -> None:
    motion = _motion(n_frames=91)  # 90 frames → 3000 ms
    provider = ScriptedVisionProvider({0: [_cap("impact", 1000, 15_000)]})
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=motion, provider=provider, fps=FPS
    )
    assert events[0].end_pts_ms == 3000


async def test_same_tag_across_segment_boundary_deduped() -> None:
    shots = [_shot(0, 75), _shot(75, 150)]  # (0,2500) and (2500,5000)
    provider = ScriptedVisionProvider(
        {0: [_cap("water_pour", 2000, 2600)], 2500: [_cap("water_pour", 2550, 3200, conf=0.7)]}
    )
    events = await detect_foley_events(
        "/v.mp4", shots=shots, motion=MotionCurve(), provider=provider, fps=FPS
    )
    assert len(events) == 1
    ev = events[0]
    assert ev.pts_ms == 2000 and ev.end_pts_ms == 3200
    assert ev.confidence == pytest.approx(0.9)  # max of the two


async def test_one_failing_segment_does_not_abort_others() -> None:
    shots = [_shot(0, 75), _shot(75, 150)]
    provider = ScriptedVisionProvider({2500: [_cap("footsteps", 2600, 3200)]}, errors={0})
    events = await detect_foley_events(
        "/v.mp4", shots=shots, motion=MotionCurve(), provider=provider, fps=FPS
    )
    assert len(events) == 1
    assert events[0].taxonomy_tag == "footsteps"


async def test_stub_provider_yields_no_events() -> None:
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=_motion(), provider=StubVisionProvider(), fps=FPS
    )
    assert events == []


async def test_events_sorted_by_onset() -> None:
    provider = ScriptedVisionProvider(
        {0: [_cap("impact", 3000, 3500), _cap("footsteps", 1000, 1500)]}
    )
    events = await detect_foley_events(
        "/v.mp4", shots=[], motion=_motion(), provider=provider, fps=FPS
    )
    assert [e.pts_ms for e in events] == [1000, 3000]

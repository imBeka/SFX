"""Timeline placement and conflict resolution (pure; no ffmpeg)."""

from __future__ import annotations

from autosfx.interfaces.sfx_provider import AudioRef, SfxResolutionResult
from autosfx.render.timeline import PlacedCue, build_timeline, merge_cues
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.schemas.license import LicenseInfo, LicenseSource

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="test")
_VIDEO_MS = 10_000


def _event(
    event_type: EventType = EventType.CLICK,
    *,
    family: EventFamily = EventFamily.SYMBOLIC,
    pts_ms: int = 1000,
    end_pts_ms: int | None = None,
    intensity: float | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        event_family=family,
        frame_idx=pts_ms // 33,
        pts_ms=pts_ms,
        end_frame_idx=end_pts_ms // 33 if end_pts_ms is not None else None,
        end_pts_ms=end_pts_ms,
        intensity=intensity,
        confidence=1.0,
        detector_source=DetectorSource.SCENE_DETECT,
    )


def _resolution(
    *,
    duration_ms: int = 500,
    target_duration_ms: int | None = None,
    loop: bool = False,
    duck: bool = False,
    gain_db: float | None = None,
    fade_in_ms: int | None = None,
    fade_out_ms: int | None = None,
) -> SfxResolutionResult:
    return SfxResolutionResult(
        audio_ref=AudioRef(
            ref="/pack/sound.wav",
            duration_ms=duration_ms,
            target_duration_ms=target_duration_ms,
            loop=loop,
            duck=duck,
            gain_db=gain_db,
            fade_in_ms=fade_in_ms,
            fade_out_ms=fade_out_ms,
        ),
        license=_LICENSE,
        sound_id="sound",
        category="test",
    )


def _cue(
    *,
    onset_ms: int,
    duration_ms: int = 500,
    event_type: EventType = EventType.CLICK,
    family: EventFamily = EventFamily.SYMBOLIC,
    gain_db: float = 0.0,
    event_index: int = 0,
) -> PlacedCue:
    return PlacedCue(
        onset_ms=onset_ms,
        duration_ms=duration_ms,
        source_path="/pack/sound.wav",
        gain_db=gain_db,
        event_index=event_index,
        event_type=event_type,
        event_family=family,
    )


# ── build_timeline ────────────────────────────────────────────────────────────


def test_one_shot_placed_at_pts_with_source_duration() -> None:
    cues = build_timeline([_event(pts_ms=1234)], [_resolution()], video_duration_ms=_VIDEO_MS)
    assert len(cues) == 1
    assert cues[0].onset_ms == 1234
    assert cues[0].duration_ms == 500
    assert cues[0].gain_db == 0.0


def test_interval_uses_target_duration() -> None:
    event = _event(pts_ms=1000, end_pts_ms=4000)
    cues = build_timeline(
        [event], [_resolution(target_duration_ms=3000, loop=True)], video_duration_ms=_VIDEO_MS
    )
    assert cues[0].duration_ms == 3000
    assert cues[0].loop is True


def test_intensity_scales_gain() -> None:
    events = [
        _event(pts_ms=1000, intensity=1.0),
        _event(pts_ms=3000, intensity=0.5),
        _event(pts_ms=5000, intensity=None),
    ]
    cues = build_timeline(events, [_resolution()] * 3, video_duration_ms=_VIDEO_MS)
    assert cues[0].gain_db == 0.0  # full intensity = nominal
    assert cues[1].gain_db == -3.0  # halfway = -3 dB
    assert cues[2].gain_db == 0.0  # no intensity = nominal


def test_cue_past_video_end_dropped_and_overhang_truncated() -> None:
    events = [_event(pts_ms=11_000), _event(pts_ms=9_800)]
    cues = build_timeline(events, [_resolution()] * 2, video_duration_ms=_VIDEO_MS)
    assert len(cues) == 1
    assert cues[0].onset_ms == 9_800
    assert cues[0].duration_ms == 200  # truncated to video end


def test_fades_clamped_to_duration() -> None:
    event = _event(pts_ms=1000, end_pts_ms=1100)
    cues = build_timeline(
        [event],
        [_resolution(target_duration_ms=100, fade_in_ms=80, fade_out_ms=120)],
        video_duration_ms=_VIDEO_MS,
    )
    cue = cues[0]
    assert cue.fade_in_ms + cue.fade_out_ms <= cue.duration_ms


def test_unresolved_events_skipped() -> None:
    events = [_event(pts_ms=1000), _event(pts_ms=2000)]
    cues = build_timeline(events, [None, _resolution()], video_duration_ms=_VIDEO_MS)
    assert len(cues) == 1
    assert cues[0].event_index == 1


# ── merge_cues ────────────────────────────────────────────────────────────────


def test_dedupes_same_type_within_window() -> None:
    cues = [
        _cue(onset_ms=1000, event_index=0),
        _cue(onset_ms=1080, event_index=1),  # within 120 ms of the first
        _cue(onset_ms=1300, event_index=2),  # far enough from the last kept
    ]
    merged = merge_cues(cues)
    assert [c.event_index for c in merged] == [0, 2]


def test_different_types_not_deduped() -> None:
    cues = [
        _cue(onset_ms=1000, event_index=0),
        _cue(onset_ms=1050, event_type=EventType.TEXT_APPEARS, event_index=1),
    ]
    assert len(merge_cues(cues)) == 2


def test_symbolic_onset_inside_diegetic_interval_dropped() -> None:
    foley = _cue(
        onset_ms=1000,
        duration_ms=3000,
        event_type=EventType.FOLEY,
        family=EventFamily.DIEGETIC,
        event_index=0,
    )
    whoosh = _cue(onset_ms=2000, event_type=EventType.SCENE_TRANSITION, event_index=1)
    merged = merge_cues([foley, whoosh])
    assert [c.event_index for c in merged] == [0]


def test_symbolic_partial_overlap_attenuated() -> None:
    foley = _cue(
        onset_ms=1000,
        duration_ms=2000,
        event_type=EventType.FOLEY,
        family=EventFamily.DIEGETIC,
        event_index=0,
    )
    # Onset before the Foley interval, but its tail overlaps it.
    whoosh = _cue(
        onset_ms=700, duration_ms=600, event_type=EventType.SCENE_TRANSITION, event_index=1
    )
    merged = merge_cues([foley, whoosh])
    assert len(merged) == 2
    attenuated = next(c for c in merged if c.event_index == 1)
    assert attenuated.gain_db == -6.0


def test_diegetic_cues_never_dropped_by_overlap() -> None:
    foley_a = _cue(
        onset_ms=1000,
        duration_ms=2000,
        event_type=EventType.FOLEY,
        family=EventFamily.DIEGETIC,
        event_index=0,
    )
    foley_b = _cue(
        onset_ms=1500,
        duration_ms=2000,
        event_type=EventType.FOLEY,
        family=EventFamily.DIEGETIC,
        event_index=1,
    )
    merged = merge_cues([foley_a, foley_b])
    assert len(merged) == 2  # overlap rules only ever touch symbolic cues


def test_output_sorted_by_onset() -> None:
    cues = [
        _cue(onset_ms=5000, event_index=0),
        _cue(onset_ms=1000, event_type=EventType.TEXT_APPEARS, event_index=1),
    ]
    merged = merge_cues(cues)
    assert [c.onset_ms for c in merged] == [1000, 5000]

"""P2 acceptance harness: the detector vs the golden fixtures (roadmap §Phase 2).

Gates: transition recall ≥ 0.9; every emitted event within ±1 frame of ground truth on CFR
*and* VFR; zero click events on cursor-free fixtures; clicks detected on the cursor fixture.
Fixture videos are tiny committed files decoded by OpenCV's bundled FFmpeg — no Docker/ffmpeg
binary needed, so this is a plain (non-integration) suite.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autosfx.detect import DetectionResult, detect_events, detect_events_async
from autosfx.schemas.event import Event, EventType

MEDIA_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "media"
GOLDEN_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "golden"
FIXTURES = ["cfr_30fps", "vfr_sample", "no_cursor", "cursor"]
CURSOR_FREE = ["cfr_30fps", "vfr_sample", "no_cursor"]

# ±1 frame of timing tolerance; in ms that is one frame period (worst fixture: 15 fps).
FRAME_TOL = 1
PTS_TOL_MS = 70


def _golden(name: str) -> list[Event]:
    payload = json.loads((GOLDEN_DIR / f"{name}.events.json").read_text(encoding="utf-8"))
    return [Event.model_validate(item) for item in payload["events"]]


@pytest.fixture(scope="module")
def results() -> dict[str, DetectionResult]:
    return {name: detect_events(str(MEDIA_DIR / f"{name}.mp4")) for name in FIXTURES}


def _matches(emitted: Event, golden: Event) -> bool:
    return (
        emitted.event_type == golden.event_type
        and abs(emitted.frame_idx - golden.frame_idx) <= FRAME_TOL
        and abs(emitted.pts_ms - golden.pts_ms) <= PTS_TOL_MS
    )


def test_transition_recall_at_least_0_9(results: dict[str, DetectionResult]) -> None:
    total = 0
    matched = 0
    for name in FIXTURES:
        golden_transitions = [
            g for g in _golden(name) if g.event_type is EventType.SCENE_TRANSITION
        ]
        total += len(golden_transitions)
        for g in golden_transitions:
            if any(_matches(e, g) for e in results[name].events):
                matched += 1
    assert total > 0
    assert matched / total >= 0.9, f"transition recall {matched}/{total} below 0.9"


@pytest.mark.parametrize("name", FIXTURES)
def test_every_emitted_event_within_one_frame_of_ground_truth(
    name: str, results: dict[str, DetectionResult]
) -> None:
    golden = _golden(name)
    for emitted in results[name].events:
        assert any(_matches(emitted, g) for g in golden), (
            f"{name}: emitted {emitted.event_type.value} at frame {emitted.frame_idx} "
            f"({emitted.pts_ms} ms) matches no golden event within ±{FRAME_TOL} frame"
        )


@pytest.mark.parametrize("name", CURSOR_FREE)
def test_zero_clicks_on_cursor_free_video(name: str, results: dict[str, DetectionResult]) -> None:
    result = results[name]
    assert not result.cursor_present
    clicks = [e for e in result.events if e.event_type is EventType.CLICK]
    assert clicks == [], f"{name}: cursor-free video emitted {len(clicks)} click(s)"


def test_cursor_fixture_clicks_and_text_detected(results: dict[str, DetectionResult]) -> None:
    result = results["cursor"]
    assert result.cursor_present
    golden = _golden("cursor")
    for g in golden:
        match = next((e for e in result.events if _matches(e, g)), None)
        assert match is not None, f"missed golden {g.event_type.value} at frame {g.frame_idx}"
        assert match.x is not None and g.x is not None and abs(match.x - g.x) <= 8
        assert match.y is not None and g.y is not None and abs(match.y - g.y) <= 8


def test_fade_is_interval_event(results: dict[str, DetectionResult]) -> None:
    (golden_fade,) = _golden("no_cursor")
    (fade,) = [e for e in results["no_cursor"].events if e.event_type is EventType.SCENE_TRANSITION]
    assert fade.end_frame_idx is not None and fade.end_pts_ms is not None
    assert golden_fade.end_frame_idx is not None
    assert abs(fade.end_frame_idx - golden_fade.end_frame_idx) <= 2


@pytest.mark.parametrize("name", FIXTURES)
def test_transitions_carry_intensity(name: str, results: dict[str, DetectionResult]) -> None:
    for e in results[name].events:
        if e.event_type is EventType.SCENE_TRANSITION:
            assert e.intensity is not None and 0.0 <= e.intensity <= 1.0


def test_shots_artifact_aligns_with_cuts(results: dict[str, DetectionResult]) -> None:
    result = results["cfr_30fps"]
    cuts = [e.frame_idx for e in result.events if e.event_type is EventType.SCENE_TRANSITION]
    assert len(result.shots) == len(cuts) + 1
    # Each shot ends where the next begins; interior boundaries are exactly the cut frames.
    for prev, nxt in zip(result.shots, result.shots[1:], strict=False):
        assert prev.end_frame == nxt.start_frame
    assert [s.start_frame for s in result.shots[1:]] == cuts


def test_events_are_time_ordered(results: dict[str, DetectionResult]) -> None:
    for name in FIXTURES:
        pts = [e.pts_ms for e in results[name].events]
        assert pts == sorted(pts)


async def test_async_wrapper_matches_sync(results: dict[str, DetectionResult]) -> None:
    result = await detect_events_async(str(MEDIA_DIR / "cfr_30fps.mp4"))
    assert result.events == results["cfr_30fps"].events

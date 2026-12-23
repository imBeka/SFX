"""Unit tests for the P2 detector internals on synthetic data (no video decode)."""

from __future__ import annotations

import numpy as np

from autosfx.detect.stream import CursorTrack, FrameAnalysis, PtsMap, _text_regions
from autosfx.detect.transitions import detect_fades
from autosfx.detect.types import DetectionConfig, MotionCurve
from autosfx.detect.ui import detect_clicks

CFG = DetectionConfig()


def _analysis(
    *,
    luma: list[float] | None = None,
    cursor_samples: dict[int, tuple[float, float] | None] | None = None,
    burst_px: dict[int, int] | None = None,
    n_frames: int = 100,
    fps: float = 30.0,
) -> FrameAnalysis:
    pts = PtsMap([round(i / fps * 1000) for i in range(n_frames)], fps)
    return FrameAnalysis(
        pts=pts,
        luma=luma or [50.0] * n_frames,
        motion=MotionCurve(),
        cursor=CursorTrack(cursor_samples or {}, CFG.cursor_sample_stride),
        burst_px=burst_px or {},
        text_candidates=[],
        width=640,
        height=360,
        fps=fps,
    )


# ── PtsMap ─────────────────────────────────────────────────────────────────────


def test_pts_map_uses_container_timestamps() -> None:
    pts = PtsMap([0, 67, 133, 2000], fps=30.0)
    assert pts.frame_to_ms(1) == 67
    assert pts.frame_to_ms(3) == 2000  # VFR: not 3/30*1000


def test_pts_map_falls_back_to_fps_past_the_table() -> None:
    pts = PtsMap([0, 33], fps=30.0)
    assert pts.frame_to_ms(90) == 3000


# ── Fade detection on a synthetic luma curve ──────────────────────────────────


def test_fade_out_detected_with_plateau_and_snap_to_black() -> None:
    # Lit at 52, ramp down over 20 frames, plateau at 2.0, then true black.
    luma = [52.0] * 30 + [52.0 - 2.5 * k for k in range(1, 20)] + [2.0, 2.0, 0.0] + [0.0] * 27
    analysis = _analysis(luma=luma, n_frames=len(luma))
    fades = detect_fades(analysis, CFG)
    assert len(fades) == 1
    start, end = fades[0]
    assert start == 30
    assert luma[end] == 0.0  # snapped to the true-black frame


def test_hard_cut_to_black_is_not_a_fade() -> None:
    luma = [52.0] * 30 + [0.0] * 30  # one-frame jump, shorter than fade_min_frames
    analysis = _analysis(luma=luma, n_frames=len(luma))
    assert detect_fades(analysis, CFG) == []


def test_fade_in_detected() -> None:
    luma = [0.0] * 30 + [2.5 * k for k in range(1, 21)] + [52.0] * 10
    analysis = _analysis(luma=luma, n_frames=len(luma))
    fades = detect_fades(analysis, CFG)
    assert len(fades) == 1
    assert fades[0][0] == 30


# ── CursorTrack: gate, interpolation, stationarity ────────────────────────────


def test_cursor_gate_requires_match_fraction() -> None:
    mostly_missing = CursorTrack({0: None, 5: None, 10: (50.0, 50.0), 15: None}, 5)
    assert not mostly_missing.present(CFG)
    mostly_matched = CursorTrack({0: (1.0, 1.0), 5: (2.0, 2.0), 10: None}, 5)
    assert mostly_matched.present(CFG)


def test_cursor_gate_empty_track_absent() -> None:
    assert not CursorTrack({}, 5).present(CFG)


def test_cursor_position_interpolates_between_samples() -> None:
    track = CursorTrack({0: (0.0, 0.0), 10: (10.0, 20.0)}, 5)
    assert track.pos_at(5) == (5.0, 10.0)
    assert track.pos_at(0) == (0.0, 0.0)
    assert track.pos_at(20) == (10.0, 20.0)  # clamps to the last known sample


def test_stationarity() -> None:
    moving = CursorTrack({0: (0.0, 0.0), 5: (30.0, 0.0), 10: (60.0, 0.0)}, 5)
    assert not moving.is_stationary(0, CFG)
    still = CursorTrack({0: (30.0, 30.0), 5: (30.0, 30.0), 10: (30.5, 30.0)}, 5)
    assert still.is_stationary(0, CFG)


# ── Click heuristic ────────────────────────────────────────────────────────────


def test_click_requires_stationary_cursor() -> None:
    samples: dict[int, tuple[float, float] | None] = {f: (10.0 * f, 0.0) for f in range(0, 60, 5)}
    analysis = _analysis(cursor_samples=samples, burst_px={30: 200})
    assert detect_clicks(analysis, CFG) == []


def test_click_emitted_and_nearby_bursts_merged() -> None:
    samples: dict[int, tuple[float, float] | None] = dict.fromkeys(range(0, 60, 5), (100.0, 100.0))
    analysis = _analysis(cursor_samples=samples, burst_px={30: 200, 36: 150})
    clicks = detect_clicks(analysis, CFG)
    assert len(clicks) == 1
    assert clicks[0].frame_idx == 30
    assert clicks[0].pts_ms == 1000
    assert (clicks[0].x, clicks[0].y) == (100, 100)


# ── Text-region extraction ────────────────────────────────────────────────────


def _changed_mask(boxes: list[tuple[int, int, int, int]]) -> np.ndarray:
    mask = np.zeros((360, 640), dtype=np.uint8)
    for x, y, w, h in boxes:
        mask[y : y + h, x : x + w] = 255
    return mask


def test_text_region_found_and_bars_merged() -> None:
    changed = _changed_mask([(380, 80, 140, 12), (380, 100, 100, 12)])
    bbox = _text_regions(changed, 640 * 360, None, CFG)
    assert bbox == (380, 80, 140, 32)  # union of both bars, shrink-wrapped


def test_text_region_near_cursor_excluded() -> None:
    changed = _changed_mask([(100, 100, 60, 12)])
    assert _text_regions(changed, 640 * 360, (120.0, 105.0), CFG) is None


def test_text_region_rejects_full_frame_change_and_tall_regions() -> None:
    assert _text_regions(_changed_mask([(0, 0, 640, 360)]), 640 * 360, None, CFG) is None
    assert _text_regions(_changed_mask([(100, 100, 12, 60)]), 640 * 360, None, CFG) is None


# ── MotionCurve ────────────────────────────────────────────────────────────────


def test_motion_curve_at_bounds() -> None:
    curve = MotionCurve(intensities=[0.0, 0.5, 1.0], peak_frames=[2])
    assert curve.at(1) == 0.5
    assert curve.at(99) is None
    assert MotionCurve().at(0) is None

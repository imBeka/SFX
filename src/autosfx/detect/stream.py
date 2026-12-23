"""Single streaming decode pass: PTS map, luma curve, motion curve, cursor track, UI stats.

One `cv2.VideoCapture` walk produces every per-frame signal the detectors need, so the video
is decoded once here (PySceneDetect does its own pass for cuts in `transitions.py`).

PTS convention (calibrated against `ffprobe -show_frames` on the VFR fixture): reading
`CAP_PROP_POS_MSEC` immediately *after* `grab()` yields the PTS of the frame just grabbed.
This is what makes `frame_idx → pts_ms` correct on VFR streams, where `idx / fps` drifts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from autosfx.detect.types import DetectionConfig, MotionCurve
from autosfx.errors import ErrorCode, MediaError

_CURSOR_TEMPLATE_PATH = Path(__file__).resolve().parent / "assets" / "cursor_arrow.png"
# The arrow tip's offset inside the sprite (hotspot).
_CURSOR_TIP_OFFSET = (1, 1)


class PtsMap:
    """frame_idx → pts_ms, built from container timestamps; falls back to idx/fps."""

    def __init__(self, pts_ms: list[int], fps: float) -> None:
        self._pts_ms = pts_ms
        self._fps = fps

    @property
    def n_frames(self) -> int:
        return len(self._pts_ms)

    def frame_to_ms(self, frame_idx: int) -> int:
        if 0 <= frame_idx < len(self._pts_ms):
            return self._pts_ms[frame_idx]
        if self._fps > 0:
            return round(frame_idx / self._fps * 1000)
        return 0


class CursorTrack:
    """Sampled cursor-tip positions (template matching) + presence gate + interpolation."""

    def __init__(self, samples: dict[int, tuple[float, float] | None], stride: int) -> None:
        self._samples = samples
        self._stride = stride
        self._matched = sorted(f for f, pos in samples.items() if pos is not None)

    def present(self, config: DetectionConfig) -> bool:
        if not self._samples:
            return False
        fraction = len(self._matched) / len(self._samples)
        return fraction >= config.cursor_presence_min_fraction

    def pos_at(self, frame_idx: int) -> tuple[float, float] | None:
        """Linearly interpolated tip position at `frame_idx`, or None if unknown."""

        if not self._matched:
            return None
        # Nearest matched samples on each side.
        lo = max((f for f in self._matched if f <= frame_idx), default=None)
        hi = min((f for f in self._matched if f >= frame_idx), default=None)
        if lo is None and hi is None:
            return None
        if lo is None:
            return self._samples[hi]  # type: ignore[index]
        if hi is None or hi == lo:
            return self._samples[lo]  # type: ignore[index]
        ax, ay = self._samples[lo]  # type: ignore[misc]
        bx, by = self._samples[hi]  # type: ignore[misc]
        t = (frame_idx - lo) / (hi - lo)
        return (ax + (bx - ax) * t, ay + (by - ay) * t)

    def is_stationary(self, frame_idx: int, config: DetectionConfig) -> bool:
        """True when the cursor barely moves over [frame_idx, frame_idx + window]."""

        a = self.pos_at(frame_idx)
        b = self.pos_at(frame_idx + config.click_window_frames)
        if a is None or b is None:
            return False
        return float(np.hypot(b[0] - a[0], b[1] - a[1])) <= config.click_stationary_px


@dataclass
class TextCandidate:
    """A new static region that appeared at `frame_idx` (potential text block)."""

    frame_idx: int
    x: int
    y: int
    w: int
    h: int


@dataclass
class FrameAnalysis:
    """Everything the streaming pass extracts from one video."""

    pts: PtsMap
    luma: list[float]
    motion: MotionCurve
    cursor: CursorTrack
    burst_px: dict[int, int]
    text_candidates: list[TextCandidate]
    width: int
    height: int
    fps: float

    @property
    def n_frames(self) -> int:
        return self.pts.n_frames


def _load_cursor_template() -> tuple[np.ndarray, np.ndarray]:
    """Return (BGR template, alpha mask) for masked template matching."""

    sprite = cv2.imread(str(_CURSOR_TEMPLATE_PATH), cv2.IMREAD_UNCHANGED)
    if sprite is None or sprite.shape[2] != 4:
        raise MediaError(
            f"cursor template missing or has no alpha: {_CURSOR_TEMPLATE_PATH}",
            code=ErrorCode.INTERNAL,
        )
    return sprite[:, :, :3].copy(), sprite[:, :, 3].copy()


def _match_cursor(
    frame_bgr: np.ndarray,
    template: np.ndarray,
    mask: np.ndarray,
    config: DetectionConfig,
) -> tuple[float, float] | None:
    """Best masked TM_SQDIFF_NORMED match; returns the tip position or None."""

    result = cv2.matchTemplate(frame_bgr, template, cv2.TM_SQDIFF_NORMED, mask=mask)
    result = np.nan_to_num(result, nan=1.0, posinf=1.0, neginf=1.0)
    min_val, _max_val, min_loc, _max_loc = cv2.minMaxLoc(result)
    if min_val > config.cursor_match_threshold:
        return None
    return (min_loc[0] + _CURSOR_TIP_OFFSET[0], min_loc[1] + _CURSOR_TIP_OFFSET[1])


def _text_regions(
    changed: np.ndarray,
    frame_area: int,
    cursor_pos: tuple[float, float] | None,
    config: DetectionConfig,
) -> tuple[int, int, int, int] | None:
    """Union bbox of text-like changed regions this frame (one block per frame), or None."""

    dilated = cv2.dilate(changed, np.ones((9, 9), np.uint8))
    n_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(dilated)
    boxes: list[tuple[int, int, int, int]] = []
    for label in range(1, n_labels):
        x, y, w, h, _area = stats[label]
        bbox_area = int(w) * int(h)
        if bbox_area < config.text_min_region_px:
            continue
        if bbox_area > frame_area * config.text_max_region_frac:
            continue
        if h == 0 or w / h < config.text_min_aspect:
            continue
        if cursor_pos is not None:
            cx, cy = x + w / 2, y + h / 2
            if np.hypot(cx - cursor_pos[0], cy - cursor_pos[1]) < config.text_cursor_exclusion_px:
                continue
        boxes.append((int(x), int(y), int(w), int(h)))
    if not boxes:
        return None
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    # Shrink-wrap the (dilation-inflated) union box to the actual changed pixels.
    ys, xs = np.nonzero(changed[y0:y1, x0:x1])
    if len(xs) == 0:
        return None
    return (
        x0 + int(xs.min()),
        y0 + int(ys.min()),
        int(xs.max() - xs.min()) + 1,
        int(ys.max() - ys.min()) + 1,
    )


@dataclass
class _PendingText:
    """A text candidate awaiting its stability confirmation."""

    candidate: TextCandidate
    crop: np.ndarray
    confirm_at: int
    done: bool = field(default=False)


def analyze(video_path: str, config: DetectionConfig) -> FrameAnalysis:
    """Stream the video once and extract all per-frame detection signals."""

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise MediaError(f"cannot open video: {video_path}", code=ErrorCode.PROBE_FAILED)
    try:
        template, template_mask = _load_cursor_template()
        fps = float(cap.get(cv2.CAP_PROP_FPS)) or 0.0
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        frame_area = max(width * height, 1)
        small_w = min(config.motion_downscale_width, max(width, 1))
        small_h = max(round(height * small_w / max(width, 1)), 1)

        pts_ms: list[int] = []
        luma: list[float] = []
        raw_motion: list[float] = [0.0]
        cursor_samples: dict[int, tuple[float, float] | None] = {}
        burst_px: dict[int, int] = {}
        pending: list[_PendingText] = []
        confirmed: list[TextCandidate] = []

        prev_gray: np.ndarray | None = None
        prev_small: np.ndarray | None = None
        idx = 0
        while True:
            if not cap.grab():
                break
            pos_ms = cap.get(cv2.CAP_PROP_POS_MSEC)  # PTS of the frame just grabbed
            ok, frame = cap.retrieve()
            if not ok:
                break
            pts_ms.append(round(pos_ms))

            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            luma.append(float(gray.mean()))
            small = cv2.resize(gray, (small_w, small_h), interpolation=cv2.INTER_AREA)

            # ── Motion (Farnebäck dense flow on the downscaled frame) ─────────
            if prev_small is not None:
                flow = cv2.calcOpticalFlowFarneback(
                    prev_small, small, None, 0.5, 3, 15, 3, 5, 1.2, 0
                )
                raw_motion.append(float(np.linalg.norm(flow, axis=2).mean()))

            # ── Cursor sampling (every Nth frame) ──────────────────────────────
            if idx % config.cursor_sample_stride == 0:
                cursor_samples[idx] = _match_cursor(frame, template, template_mask, config)

            # ── Frame diff: click bursts + text candidates ─────────────────────
            if prev_gray is not None:
                changed = (cv2.absdiff(gray, prev_gray) > config.text_diff_threshold).astype(
                    np.uint8
                ) * 255
                if changed.any():
                    last_pos = next(
                        (
                            cursor_samples[f]
                            for f in sorted(cursor_samples, reverse=True)
                            if cursor_samples[f] is not None and f <= idx
                        ),
                        None,
                    )
                    if last_pos is not None:
                        r = config.click_burst_radius_px
                        cx, cy = round(last_pos[0]), round(last_pos[1])
                        # The sprite's own pixels must not count as click feedback —
                        # blank its footprint (with margin) so cursor motion isn't a burst.
                        th, tw = template.shape[:2]
                        m = 4
                        masked = changed.copy()
                        masked[
                            max(cy - _CURSOR_TIP_OFFSET[1] - m, 0) : cy + th + m,
                            max(cx - _CURSOR_TIP_OFFSET[0] - m, 0) : cx + tw + m,
                        ] = 0
                        window = masked[max(cy - r, 0) : cy + r, max(cx - r, 0) : cx + r]
                        count = int(np.count_nonzero(window))
                        if count >= config.click_burst_min_pixels:
                            burst_px[idx] = count
                    bbox = _text_regions(changed, frame_area, last_pos, config)
                    if bbox is not None:
                        x, y, w, h = bbox
                        pending.append(
                            _PendingText(
                                candidate=TextCandidate(frame_idx=idx, x=x, y=y, w=w, h=h),
                                crop=gray[y : y + h, x : x + w].copy(),
                                confirm_at=idx + config.text_min_stable_frames,
                            )
                        )

            # ── Confirm pending text candidates (region must stay static) ─────
            for item in pending:
                if item.done or idx < item.confirm_at:
                    continue
                c = item.candidate
                crop_now = gray[c.y : c.y + c.h, c.x : c.x + c.w]
                if crop_now.shape == item.crop.shape:
                    diff = float(cv2.absdiff(crop_now, item.crop).mean())
                    if diff < 3.0:
                        confirmed.append(c)
                item.done = True

            prev_gray = gray
            prev_small = small
            idx += 1
    finally:
        cap.release()

    # Normalize motion to [0,1]; treat a near-static video as all-zero.
    motion = MotionCurve()
    if raw_motion:
        peak = max(raw_motion)
        if peak > 1e-3:
            intensities = [min(v / peak, 1.0) for v in raw_motion]
        else:
            intensities = [0.0] * len(raw_motion)
        peaks = [
            i
            for i in range(1, len(intensities) - 1)
            if intensities[i] >= config.motion_peak_floor
            and intensities[i] >= intensities[i - 1]
            and intensities[i] > intensities[i + 1]
        ]
        motion = MotionCurve(intensities=intensities, peak_frames=peaks)

    return FrameAnalysis(
        pts=PtsMap(pts_ms, fps),
        luma=luma,
        motion=motion,
        cursor=CursorTrack(cursor_samples, config.cursor_sample_stride),
        burst_px=burst_px,
        text_candidates=confirmed,
        width=width,
        height=height,
        fps=fps,
    )


__all__ = ["CursorTrack", "FrameAnalysis", "PtsMap", "TextCandidate", "analyze"]

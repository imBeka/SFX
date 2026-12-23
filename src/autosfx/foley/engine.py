"""Foley detection engine (PF).

Turns P2's shared shot/motion artifacts plus a temporal video captioner into timestamped
diegetic `Event`s. Shots are merged into caption segments (cost-capped), captioned
concurrently, then each caption becomes an interval FOLEY event whose onset is snapped to the
nearest optical-flow motion peak (spec §15.4) and whose `intensity` is read off the motion
curve. Same-tag captions that straddle a segment boundary are de-duplicated.

Pure-ish: the only I/O is delegated to the injected `VisionProvider`. `FoleyConfig` keeps
every knob local to this package (mirrors `DetectionConfig`); it is not a frozen contract.
"""

from __future__ import annotations

import asyncio
import bisect

from pydantic import BaseModel, ConfigDict, Field

from autosfx.detect.types import MotionCurve, Shot
from autosfx.errors import ProviderError
from autosfx.foley.taxonomy import CANONICAL_TAGS, normalize_tag
from autosfx.interfaces.vision_provider import VideoSegmentRef, VisionProvider
from autosfx.logging import get_logger
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType

logger = get_logger(__name__)

_DEFAULT_PROMPT = (
    "You are a sound designer analyzing a short video clip. List only physical, "
    "sound-producing actions visible in THIS clip — liquid pouring, footsteps, impacts, "
    "doors opening or closing, typing, cloth movement, glass clinks, paper rustling, etc. "
    "Ignore background music, speech, and on-screen UI graphics.\n\n"
    'Return a JSON array. Each item: {"tag": <snake_case AudioSet-style class>, '
    '"start_ms": <int>, "end_ms": <int>, "description": <short sound-design prompt>, '
    '"confidence": <0..1>}. Times are in milliseconds measured from the START of THIS clip. '
    "Prefer these tags when they fit: " + ", ".join(sorted(CANONICAL_TAGS)) + ". "
    "If nothing audible happens, return []."
)


class FoleyConfig(BaseModel):
    """Tunable knobs for the Foley pass. Defaults suit short (<=2 min) promo/ad clips."""

    model_config = ConfigDict(extra="forbid")

    caption_prompt: str = _DEFAULT_PROMPT
    min_segment_ms: int = Field(default=1000, ge=0, description="Merge shots shorter than this")
    max_segments: int = Field(default=12, ge=1, description="Cap on caption requests per job")
    caption_concurrency: int = Field(default=2, ge=1)
    min_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    min_event_ms: int = Field(default=200, ge=0, description="Drop captions shorter than this")
    onset_snap_tolerance_ms: int = Field(
        default=250, ge=0, description="Snap onset to a motion peak within this window (§15.4)"
    )
    merge_gap_ms: int = Field(
        default=200, ge=0, description="Same-tag events within this gap are merged"
    )


async def detect_foley_events(
    video_path: str,
    *,
    shots: list[Shot],
    motion: MotionCurve,
    provider: VisionProvider,
    fps: float,
    config: FoleyConfig | None = None,
) -> list[Event]:
    """Caption `video_path`'s shots and return onset-aligned diegetic FOLEY events."""

    config = config or FoleyConfig()
    max_frame = len(motion.intensities) - 1 if motion.intensities else None
    video_end_ms = _video_end_ms(shots, max_frame, fps)

    segments = _build_segments(shots, video_end_ms, config)
    if not segments:
        return []

    captions = await _caption_segments(video_path, segments, provider, config)
    events = [
        ev
        for caption in captions
        if (ev := _to_event(caption, motion, fps, max_frame, video_end_ms, config)) is not None
    ]
    return _dedupe(events, config.merge_gap_ms)


# ── captioning ────────────────────────────────────────────────────────────────
async def _caption_segments(
    video_path: str,
    segments: list[tuple[int, int]],
    provider: VisionProvider,
    config: FoleyConfig,
) -> list:
    sem = asyncio.Semaphore(config.caption_concurrency)

    async def _one(seg: tuple[int, int]) -> list:
        async with sem:
            ref = VideoSegmentRef(storage_key=video_path, start_ms=seg[0], end_ms=seg[1])
            try:
                return await provider.caption_segment(ref, config.caption_prompt)
            except ProviderError as exc:
                logger.warning(
                    "foley_segment_skipped", start_ms=seg[0], end_ms=seg[1], error=str(exc)
                )
                return []

    batches = await asyncio.gather(*[_one(seg) for seg in segments])
    return [caption for batch in batches for caption in batch]


# ── segment selection ───────────────────────────────────────────────────────────
def _build_segments(
    shots: list[Shot], video_end_ms: int, config: FoleyConfig
) -> list[tuple[int, int]]:
    if not shots:
        return [(0, video_end_ms)] if video_end_ms > 0 else []

    merged: list[tuple[int, int]] = []
    cur_start, cur_end = shots[0].start_ms, shots[0].end_ms
    for shot in shots[1:]:
        if (cur_end - cur_start) >= config.min_segment_ms:
            merged.append((cur_start, cur_end))
            cur_start, cur_end = shot.start_ms, shot.end_ms
        else:
            cur_end = max(cur_end, shot.end_ms)
    merged.append((cur_start, cur_end))

    # Fold a too-short trailing remainder into the previous segment.
    if len(merged) >= 2 and (merged[-1][1] - merged[-1][0]) < config.min_segment_ms:
        last = merged.pop()
        prev = merged.pop()
        merged.append((prev[0], last[1]))

    if len(merged) > config.max_segments:
        merged = _bucket(merged, config.max_segments)
    return merged


def _bucket(segments: list[tuple[int, int]], k: int) -> list[tuple[int, int]]:
    """Union `segments` into at most `k` contiguous buckets of ~equal total duration."""

    total = sum(e - s for s, e in segments)
    if k <= 1 or total <= 0:
        return [(segments[0][0], segments[-1][1])]
    target = total / k
    buckets: list[tuple[int, int]] = []
    cur_start, cur_end = segments[0]
    acc = cur_end - cur_start
    for s, e in segments[1:]:
        if len(buckets) < k - 1 and acc >= target:
            buckets.append((cur_start, cur_end))
            cur_start, cur_end, acc = s, e, e - s
        else:
            cur_end = e
            acc += e - s
    buckets.append((cur_start, cur_end))
    return buckets


# ── caption → event ─────────────────────────────────────────────────────────────
def _to_event(
    caption,
    motion: MotionCurve,
    fps: float,
    max_frame: int | None,
    video_end_ms: int,
    config: FoleyConfig,
) -> Event | None:
    if caption.confidence < config.min_confidence:
        return None
    start_ms = _clamp(caption.start_ms, 0, video_end_ms)
    end_ms = _clamp(caption.end_ms, 0, video_end_ms)
    if end_ms - start_ms < config.min_event_ms:
        return None

    start_frame = _ms_to_frame(start_ms, fps, max_frame)
    snapped_frame, snapped_ms = _snap_onset(start_ms, start_frame, motion, fps, end_ms, config)
    end_frame = max(_ms_to_frame(end_ms, fps, max_frame), snapped_frame)

    return Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=snapped_frame,
        pts_ms=snapped_ms,
        end_frame_idx=end_frame,
        end_pts_ms=end_ms,
        intensity=motion.at(snapped_frame),
        taxonomy_tag=normalize_tag(caption.taxonomy_tag),
        description=caption.description or None,
        confidence=caption.confidence,
        detector_source=DetectorSource.VLM_CAPTION,
    )


def _snap_onset(
    start_ms: int,
    start_frame: int,
    motion: MotionCurve,
    fps: float,
    end_ms: int,
    config: FoleyConfig,
) -> tuple[int, int]:
    """Snap the onset to the nearest motion peak within tolerance, if it stays valid."""

    peaks = motion.peak_frames
    if not peaks or fps <= 0:
        return start_frame, start_ms
    i = bisect.bisect_left(peaks, start_frame)
    candidates = [peaks[j] for j in (i, i - 1) if 0 <= j < len(peaks)]
    best = min(candidates, key=lambda p: abs(p - start_frame))
    peak_ms = round(best / fps * 1000)
    if (
        abs(peak_ms - start_ms) <= config.onset_snap_tolerance_ms
        and peak_ms < end_ms - config.min_event_ms
    ):
        return best, peak_ms
    return start_frame, start_ms


# ── dedupe ────────────────────────────────────────────────────────────────────
def _dedupe(events: list[Event], merge_gap_ms: int) -> list[Event]:
    if not events:
        return []
    ordered = sorted(events, key=lambda e: (e.taxonomy_tag or "", e.pts_ms, e.frame_idx))
    merged: list[Event] = []
    for ev in ordered:
        if merged:
            last = merged[-1]
            last_end = last.end_pts_ms if last.end_pts_ms is not None else last.pts_ms
            if last.taxonomy_tag == ev.taxonomy_tag and ev.pts_ms <= last_end + merge_gap_ms:
                merged[-1] = _merge_two(last, ev)
                continue
        merged.append(ev)
    return sorted(merged, key=lambda e: (e.pts_ms, e.frame_idx))


def _merge_two(a: Event, b: Event) -> Event:
    a_end = a.end_pts_ms if a.end_pts_ms is not None else a.pts_ms
    b_end = b.end_pts_ms if b.end_pts_ms is not None else b.pts_ms
    a_endf = a.end_frame_idx if a.end_frame_idx is not None else a.frame_idx
    b_endf = b.end_frame_idx if b.end_frame_idx is not None else b.frame_idx
    description = (
        a.description if len(a.description or "") >= len(b.description or "") else b.description
    )
    return a.model_copy(
        update={
            "end_pts_ms": max(a_end, b_end),
            "end_frame_idx": max(a_endf, b_endf),
            "confidence": max(a.confidence, b.confidence),
            "intensity": _max_opt(a.intensity, b.intensity),
            "description": description,
        }
    )


# ── helpers ─────────────────────────────────────────────────────────────────────
def _video_end_ms(shots: list[Shot], max_frame: int | None, fps: float) -> int:
    if max_frame is not None and fps > 0:
        return round(max_frame / fps * 1000)
    if shots:
        return max(s.end_ms for s in shots)
    return 0


def _ms_to_frame(ms: int, fps: float, max_frame: int | None) -> int:
    frame = round(ms / 1000 * fps) if fps > 0 else 0
    frame = max(frame, 0)
    if max_frame is not None and frame > max_frame:
        frame = max_frame
    return frame


def _clamp(value: int, low: int, high: int) -> int:
    return min(max(value, low), high)


def _max_opt(a: float | None, b: float | None) -> float | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(a, b)


__all__ = ["FoleyConfig", "detect_foley_events"]

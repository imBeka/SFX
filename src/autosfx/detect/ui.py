"""Conditional UI mode: cursor-gated clicks + text-appearance (secondary, best-effort — C4).

This whole mode self-activates only when the cursor presence gate passes; on general video it
emits **nothing** (the hard P2 gate: zero click events on cursor-free input). Modifier
classification (button/link, heading/body) and OCR confirmation are P5 scope.
"""

from __future__ import annotations

from autosfx.detect.stream import FrameAnalysis
from autosfx.detect.types import DetectionConfig
from autosfx.schemas.event import DetectorSource, Event, EventType


def detect_clicks(analysis: FrameAnalysis, config: DetectionConfig) -> list[Event]:
    """Clicks = a frame-diff burst near a *stationary* cursor (visible click feedback)."""

    events: list[Event] = []
    last_click_frame: int | None = None
    for frame in sorted(analysis.burst_px):
        # A flash appearing and disappearing is one click — merge nearby bursts.
        if last_click_frame is not None and frame - last_click_frame <= config.click_merge_frames:
            continue
        if not analysis.cursor.is_stationary(frame, config):
            continue
        pos = analysis.cursor.pos_at(frame)
        if pos is None:
            continue
        last_click_frame = frame
        events.append(
            Event(
                event_type=EventType.CLICK,
                x=round(pos[0]),
                y=round(pos[1]),
                frame_idx=frame,
                pts_ms=analysis.pts.frame_to_ms(frame),
                confidence=0.9,
                detector_source=DetectorSource.CURSOR_TEMPLATE,
            )
        )
    return events


def detect_text(analysis: FrameAnalysis, config: DetectionConfig) -> list[Event]:
    """Text-appearance = a new wide static region that survived the stability check."""

    events: list[Event] = []
    last_frame: int | None = None
    for candidate in sorted(analysis.text_candidates, key=lambda c: c.frame_idx):
        # One event per appearance: collapse candidates from the same change.
        if last_frame is not None and candidate.frame_idx - last_frame <= config.click_merge_frames:
            continue
        last_frame = candidate.frame_idx
        events.append(
            Event(
                event_type=EventType.TEXT_APPEARS,
                x=candidate.x,
                y=candidate.y,
                frame_idx=candidate.frame_idx,
                pts_ms=analysis.pts.frame_to_ms(candidate.frame_idx),
                confidence=0.6,  # no OCR confirmation until P5
                detector_source=DetectorSource.FRAME_DIFF_OCR,
            )
        )
    return events


def build_ui_events(analysis: FrameAnalysis, config: DetectionConfig) -> list[Event]:
    """All UI-mode events, or [] when the cursor presence gate does not pass."""

    if not analysis.cursor.present(config):
        return []
    return [*detect_clicks(analysis, config), *detect_text(analysis, config)]


__all__ = ["build_ui_events", "detect_clicks", "detect_text"]

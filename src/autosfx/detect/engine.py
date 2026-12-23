"""Deterministic detection orchestrator (P2).

`detect_events()` is the synchronous core (CV work is CPU-bound); `detect_events_async()` is
the thin wrapper the P4 worker pipeline will call from the DETECTING stage. Inputs are local
file paths (the pipeline's normalized CFR file); outputs are Event-schema objects plus the
shots + motion artifacts the Foley workstream (PF) consumes.
"""

from __future__ import annotations

import asyncio

from autosfx.detect.stream import analyze
from autosfx.detect.transitions import build_transitions
from autosfx.detect.types import DetectionConfig, DetectionResult
from autosfx.detect.ui import build_ui_events


def detect_events(video_path: str, config: DetectionConfig | None = None) -> DetectionResult:
    """Run all deterministic detectors over `video_path` and return the merged result."""

    cfg = config or DetectionConfig()
    analysis = analyze(video_path, cfg)
    transition_events, shots = build_transitions(video_path, analysis, cfg)
    ui_events = build_ui_events(analysis, cfg)
    events = sorted([*transition_events, *ui_events], key=lambda e: (e.pts_ms, e.frame_idx))
    return DetectionResult(
        events=events,
        shots=shots,
        motion=analysis.motion,
        cursor_present=analysis.cursor.present(cfg),
    )


async def detect_events_async(
    video_path: str, config: DetectionConfig | None = None
) -> DetectionResult:
    """Async wrapper for the worker pipeline; runs the CPU-bound pass in a thread."""

    return await asyncio.to_thread(detect_events, video_path, config)


__all__ = ["detect_events", "detect_events_async"]

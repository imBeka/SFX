"""Deterministic detection engine (P2).

Classical-CV detectors over a local video file: PySceneDetect cuts + luma-curve fades
(primary), an optical-flow motion/onset curve, and a cursor-gated conditional UI mode
(clicks + text-appearance). Shot boundaries and the motion curve are shared artifacts for
the Foley workstream (PF).
"""

from __future__ import annotations

from autosfx.detect.engine import detect_events, detect_events_async
from autosfx.detect.types import DetectionConfig, DetectionResult, MotionCurve, Shot

__all__ = [
    "DetectionConfig",
    "DetectionResult",
    "MotionCurve",
    "Shot",
    "detect_events",
    "detect_events_async",
]

"""Scene transitions — the PRIMARY deterministic signal (promo/ads → whoosh/impact).

Cuts come from PySceneDetect's `ContentDetector`; fades are found on the mean-luma curve
ourselves (monotonic ramp to/from black), which gives clean interval events and avoids
ThresholdDetector's boundary-placement quirks.

Timestamps: PySceneDetect's `FrameTimecode` assumes the container's *nominal* fps, which is
wrong on VFR — so only its **frame numbers** are used (sequential decode order, identical to
the `PtsMap` indexing) and every `pts_ms` is resolved through the `PtsMap`.
"""

from __future__ import annotations

from scenedetect import ContentDetector, detect

from autosfx.detect.stream import FrameAnalysis
from autosfx.detect.types import DetectionConfig, Shot
from autosfx.schemas.event import DetectorSource, Event, EventType, Modifier


def detect_cut_frames(video_path: str, config: DetectionConfig) -> list[int]:
    """Frame indices where a hard cut starts a new scene (PySceneDetect ContentDetector)."""

    scene_list = detect(
        video_path,
        ContentDetector(
            threshold=config.content_threshold,
            min_scene_len=config.min_scene_len_frames,
        ),
    )
    # The first scene starts at frame 0 (not a cut); each later scene start is a cut.
    return [start.get_frames() for start, _end in scene_list[1:]]


def detect_fades(analysis: FrameAnalysis, config: DetectionConfig) -> list[tuple[int, int]]:
    """(start_frame, end_frame) fade-to/from-black ramps found on the mean-luma curve."""

    luma = analysis.luma
    floor = config.fade_luma_floor
    fades: list[tuple[int, int]] = []
    n = len(luma)
    i = 1
    while i < n:
        base = luma[i - 1]
        # Fade-out: luma drops from a lit frame and rides a non-increasing ramp to ~black.
        if base > floor and luma[i] < base * config.fade_relative_drop:
            j = i
            while j + 1 < n and luma[j] > floor and luma[j + 1] <= luma[j]:
                j += 1
            if luma[j] <= floor and j - i + 1 >= config.fade_min_frames:
                # Encoders plateau just above true black (e.g. 2.0, 2.0, 0.0); snap the end
                # to the first *true-black* frame if one lands within a short look-ahead.
                for k in range(j + 1, min(j + 1 + config.fade_min_frames, n)):
                    if luma[k] > luma[j]:
                        break
                    if luma[k] <= 0.5:
                        j = k
                        break
                fades.append((i, j))  # end = the fully-black frame
                i = j + 1
                continue
        # Fade-in: luma rises out of ~black on a strictly increasing ramp to a lit frame.
        if base <= floor and luma[i] > base:
            j = i
            while j + 1 < n and luma[j + 1] > luma[j]:
                j += 1
            if luma[j] > floor and j - i + 1 >= config.fade_min_frames:
                fades.append((i, j))  # end = first fully-lit frame
                i = j + 1
                continue
        i += 1
    return fades


def build_transitions(
    video_path: str, analysis: FrameAnalysis, config: DetectionConfig
) -> tuple[list[Event], list[Shot]]:
    """Cut + fade events (intensity from the motion curve) and the shots artifact for PF."""

    cut_frames = detect_cut_frames(video_path, config)
    fades = detect_fades(analysis, config)

    # A ContentDetector hit inside a fade ramp is the same transition — the fade wins.
    cut_frames = [f for f in cut_frames if not any(start <= f <= end for start, end in fades)]

    events: list[Event] = []
    for frame in cut_frames:
        events.append(
            Event(
                event_type=EventType.SCENE_TRANSITION,
                modifiers=[Modifier.CUT],
                frame_idx=frame,
                pts_ms=analysis.pts.frame_to_ms(frame),
                intensity=analysis.motion.at(frame),
                confidence=1.0,
                detector_source=DetectorSource.SCENE_DETECT,
            )
        )
    for start, end in fades:
        events.append(
            Event(
                event_type=EventType.SCENE_TRANSITION,
                modifiers=[Modifier.FADE],
                frame_idx=start,
                pts_ms=analysis.pts.frame_to_ms(start),
                end_frame_idx=end,
                end_pts_ms=analysis.pts.frame_to_ms(end),
                intensity=analysis.motion.at(start),
                confidence=0.9,
                detector_source=DetectorSource.SCENE_DETECT,
            )
        )
    events.sort(key=lambda e: e.pts_ms)

    # Shots: segments between boundaries (cuts start a shot; a fade's end starts one).
    boundaries = sorted({*cut_frames, *(end for _start, end in fades)})
    n = analysis.n_frames
    shots: list[Shot] = []
    prev = 0
    for boundary in [*boundaries, n]:
        if boundary <= prev or prev >= n:
            continue
        shots.append(
            Shot(
                start_frame=prev,
                end_frame=boundary,
                start_ms=analysis.pts.frame_to_ms(prev),
                end_ms=analysis.pts.frame_to_ms(min(boundary, n - 1)),
            )
        )
        prev = boundary
    return events, shots


__all__ = ["build_transitions", "detect_cut_frames", "detect_fades"]

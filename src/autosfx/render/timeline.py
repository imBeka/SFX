"""Cue timeline: place resolved events on the output clock and resolve conflicts (P3).

Pure functions over contract types — no I/O, no ffmpeg. `build_timeline` turns
(event, resolution) pairs into `PlacedCue`s clamped to the video; `merge_cues` applies the
spec §15.7 step-3 rules: near-simultaneous same-type cues collapse, and a generic symbolic
cue never stacks on top of an overlapping specific diegetic cue.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from autosfx.interfaces.sfx_provider import SfxResolutionResult
from autosfx.schemas.event import Event, EventFamily, EventType

_INTENSITY_GAIN_RANGE_DB = -6.0  # zero-intensity cues sit this far under nominal gain
_DEFAULT_ONESHOT_MS = 1000  # used only if a one-shot's source duration is unknown

DEDUPE_WINDOW_MS = 120
OVERLAP_ATTENUATION_DB = -6.0


class PlacedCue(BaseModel):
    """One sound placed on the output timeline (render-internal)."""

    model_config = ConfigDict(extra="forbid")

    onset_ms: int = Field(ge=0)
    duration_ms: int = Field(gt=0)
    source_path: str
    source_duration_ms: int | None = None
    gain_db: float = 0.0
    fade_in_ms: int = Field(default=0, ge=0)
    fade_out_ms: int = Field(default=0, ge=0)
    loop: bool = False
    duck: bool = False
    event_index: int
    event_type: EventType
    event_family: EventFamily

    @property
    def end_ms(self) -> int:
        return self.onset_ms + self.duration_ms


def build_timeline(
    events: list[Event],
    resolutions: list[SfxResolutionResult | None],
    *,
    video_duration_ms: int,
) -> list[PlacedCue]:
    """Place each resolved event as a cue, clamped to the video duration.

    `resolutions` is parallel to `events`; `None` entries (unresolvable events) are skipped.
    Cue duration = the resolution's `target_duration_ms`, else the event interval, else the
    source's own duration (one-shot). Gain = the resolution's gain plus intensity scaling —
    full intensity plays at nominal level, low intensity sits up to 6 dB under it.
    """

    cues: list[PlacedCue] = []
    for index, (event, resolution) in enumerate(zip(events, resolutions, strict=True)):
        if resolution is None:
            continue
        onset_ms = event.pts_ms
        if onset_ms >= video_duration_ms:
            continue

        audio = resolution.audio_ref
        duration_ms = audio.target_duration_ms
        if duration_ms is None and event.end_pts_ms is not None:
            duration_ms = event.end_pts_ms - event.pts_ms
        if duration_ms is None:
            duration_ms = audio.duration_ms or _DEFAULT_ONESHOT_MS
        duration_ms = min(duration_ms, video_duration_ms - onset_ms)
        if duration_ms <= 0:
            continue

        gain_db = audio.gain_db or 0.0
        if event.intensity is not None:
            gain_db += _INTENSITY_GAIN_RANGE_DB * (1.0 - event.intensity)

        fade_in_ms = min(audio.fade_in_ms or 0, duration_ms // 2)
        fade_out_ms = min(audio.fade_out_ms or 0, duration_ms - fade_in_ms)

        cues.append(
            PlacedCue(
                onset_ms=onset_ms,
                duration_ms=duration_ms,
                source_path=audio.ref,
                source_duration_ms=audio.duration_ms,
                gain_db=gain_db,
                fade_in_ms=fade_in_ms,
                fade_out_ms=fade_out_ms,
                loop=audio.loop,
                duck=audio.duck,
                event_index=index,
                event_type=event.event_type,
                event_family=event.event_family,
            )
        )
    return sorted(cues, key=lambda c: (c.onset_ms, c.event_index))


def merge_cues(
    cues: list[PlacedCue],
    *,
    dedupe_window_ms: int = DEDUPE_WINDOW_MS,
    overlap_attenuation_db: float = OVERLAP_ATTENUATION_DB,
) -> list[PlacedCue]:
    """Resolve cue conflicts (spec §15.7 step 3); returns a new, time-sorted list.

    1. Cues of the same event type whose onsets fall within `dedupe_window_ms` collapse to
       the earliest one.
    2. A SYMBOLIC cue overlapping a DIEGETIC cue is dropped when its onset lies inside the
       diegetic interval, and attenuated by `overlap_attenuation_db` on partial overlap —
       a generic whoosh must not bury a specific pour.
    """

    ordered = sorted(cues, key=lambda c: (c.onset_ms, c.event_index))

    deduped: list[PlacedCue] = []
    last_onset_by_type: dict[EventType, int] = {}
    for cue in ordered:
        last = last_onset_by_type.get(cue.event_type)
        if last is not None and cue.onset_ms - last < dedupe_window_ms:
            continue
        last_onset_by_type[cue.event_type] = cue.onset_ms
        deduped.append(cue)

    diegetic = [c for c in deduped if c.event_family is EventFamily.DIEGETIC]
    merged: list[PlacedCue] = []
    for cue in deduped:
        if cue.event_family is EventFamily.DIEGETIC:
            merged.append(cue)
            continue
        drop = False
        attenuate = False
        for other in diegetic:
            if cue.onset_ms < other.end_ms and cue.end_ms > other.onset_ms:
                if other.onset_ms <= cue.onset_ms < other.end_ms:
                    drop = True
                    break
                attenuate = True
        if drop:
            continue
        if attenuate:
            cue = cue.model_copy(update={"gain_db": cue.gain_db + overlap_attenuation_db})
        merged.append(cue)

    return sorted(merged, key=lambda c: (c.onset_ms, c.event_index))


__all__ = [
    "DEDUPE_WINDOW_MS",
    "OVERLAP_ATTENUATION_DB",
    "PlacedCue",
    "build_timeline",
    "merge_cues",
]

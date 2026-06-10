"""The Event schema — the system linchpin (roadmap correction C3).

Every detector (P2 scene/diff/OCR/cursor, P5 VLM) *writes* an `Event`; the mapping engine,
render engine, and preview UI *read* it. Freezing it in Phase 0 is what lets the three heavy
workstreams build in parallel without churn.

Timestamp design follows spec §5: `frame_idx` is the integer frame index in the normalized
(CFR) stream, and `pts_ms` is the presentation timestamp in milliseconds. Carrying an explicit
`pts_ms` (rather than recomputing `frame_idx / fps`) is what makes the schema VFR-safe — it
mirrors PySceneDetect's `FrameTimecode` semantics so P2 can adopt them directly.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autosfx.schemas.license import LicenseInfo, LicenseSource


class EventType(StrEnum):
    """The on-screen event classes (spec §4.1 / §8)."""

    CLICK = "click"
    TYPING = "typing"
    TEXT_APPEARS = "text_appears"
    SCENE_TRANSITION = "scene_transition"
    MODAL_OPEN = "modal_open"
    NOTIFICATION = "notification"
    HOVER = "hover"


class Modifier(StrEnum):
    """Qualifiers that refine an event type (spec §8 "Modifiers" column)."""

    # click
    BUTTON = "button"
    LINK = "link"
    TOGGLE = "toggle"
    # typing
    PER_CHAR = "per_char"
    PASTE = "paste"
    # text_appears
    HEADING = "heading"
    BODY = "body"
    # scene_transition
    CUT = "cut"
    FADE = "fade"
    SLIDE = "slide"


class DetectorSource(StrEnum):
    """Which detector emitted the event (drives confidence handling & debugging)."""

    SCENE_DETECT = "scene_detect"
    FRAME_DIFF_OCR = "frame_diff_ocr"
    CURSOR_TEMPLATE = "cursor_template"
    VLM = "vlm"


# Which modifiers are valid for each event type. Empty set => the type takes no modifiers.
ALLOWED_MODIFIERS: dict[EventType, frozenset[Modifier]] = {
    EventType.CLICK: frozenset({Modifier.BUTTON, Modifier.LINK, Modifier.TOGGLE}),
    EventType.TYPING: frozenset({Modifier.PER_CHAR, Modifier.PASTE}),
    EventType.TEXT_APPEARS: frozenset({Modifier.HEADING, Modifier.BODY}),
    EventType.SCENE_TRANSITION: frozenset({Modifier.CUT, Modifier.FADE, Modifier.SLIDE}),
    EventType.MODAL_OPEN: frozenset(),
    EventType.NOTIFICATION: frozenset(),
    EventType.HOVER: frozenset(),
}


class SfxResolution(BaseModel):
    """How an event was resolved to a concrete sound (filled by the mapping/render stage)."""

    model_config = ConfigDict(extra="forbid")

    sound_id: str
    category: str | None = None
    provider: LicenseSource
    license: LicenseInfo


class Event(BaseModel):
    """A single detected on-screen event with a frame-accurate timestamp."""

    model_config = ConfigDict(extra="forbid")

    event_type: EventType
    modifiers: list[Modifier] = Field(default_factory=list)
    x: int | None = Field(
        default=None, description="Cursor/feedback x (px); None for global events"
    )
    y: int | None = Field(
        default=None, description="Cursor/feedback y (px); None for global events"
    )
    frame_idx: int = Field(ge=0, description="Frame index in the normalized CFR stream")
    pts_ms: int = Field(ge=0, description="Presentation timestamp in milliseconds (VFR-safe)")
    confidence: float = Field(ge=0.0, le=1.0)
    detector_source: DetectorSource
    sfx_resolution: SfxResolution | None = None

    @model_validator(mode="after")
    def _check_modifiers(self) -> Event:
        allowed = ALLOWED_MODIFIERS[self.event_type]
        invalid = [m for m in self.modifiers if m not in allowed]
        if invalid:
            names = ", ".join(m.value for m in invalid)
            raise ValueError(
                f"modifier(s) {names!r} are not valid for event_type {self.event_type.value!r}"
            )
        if len(set(self.modifiers)) != len(self.modifiers):
            raise ValueError("modifiers must not contain duplicates")
        return self


__all__ = [
    "ALLOWED_MODIFIERS",
    "DetectorSource",
    "Event",
    "EventType",
    "Modifier",
    "SfxResolution",
]

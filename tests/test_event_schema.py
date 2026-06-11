"""Event schema (the linchpin contract) — accepts valid events, rejects malformed ones."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from autosfx.schemas.event import (
    DetectorSource,
    Event,
    EventFamily,
    EventType,
    Modifier,
)


def test_valid_scene_transition() -> None:
    event = Event(
        event_type=EventType.SCENE_TRANSITION,
        modifiers=[Modifier.CUT],
        frame_idx=90,
        pts_ms=3000,
        confidence=0.95,
        detector_source=DetectorSource.SCENE_DETECT,
    )
    assert event.pts_ms == 3000
    assert event.x is None  # global event has no location
    assert event.event_family is EventFamily.SYMBOLIC  # default preserves point-event behavior
    assert event.end_pts_ms is None  # point event


def test_valid_diegetic_foley_interval() -> None:
    event = Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=120,
        pts_ms=4000,
        end_frame_idx=180,
        end_pts_ms=6000,
        intensity=0.7,
        taxonomy_tag="water_pour",
        description="a glass of water being poured",
        confidence=0.82,
        detector_source=DetectorSource.VLM_CAPTION,
    )
    restored = Event.model_validate_json(event.model_dump_json())
    assert restored == event
    assert restored.taxonomy_tag == "water_pour"
    assert restored.end_pts_ms == 6000


def test_interval_end_before_start_rejected() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_type=EventType.FOLEY,
            event_family=EventFamily.DIEGETIC,
            frame_idx=180,
            pts_ms=6000,
            end_pts_ms=4000,
            confidence=0.5,
            detector_source=DetectorSource.VLM_CAPTION,
        )


def test_valid_click_with_location() -> None:
    event = Event(
        event_type=EventType.CLICK,
        modifiers=[Modifier.BUTTON],
        x=640,
        y=360,
        frame_idx=12,
        pts_ms=400,
        confidence=0.8,
        detector_source=DetectorSource.CURSOR_TEMPLATE,
    )
    assert event.x == 640


def test_json_round_trip() -> None:
    event = Event(
        event_type=EventType.NOTIFICATION,
        frame_idx=5,
        pts_ms=166,
        confidence=0.6,
        detector_source=DetectorSource.VLM,
    )
    restored = Event.model_validate_json(event.model_dump_json())
    assert restored == event


def test_confidence_out_of_range_rejected() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_type=EventType.CLICK,
            frame_idx=1,
            pts_ms=33,
            confidence=1.5,
            detector_source=DetectorSource.CURSOR_TEMPLATE,
        )


def test_negative_frame_idx_rejected() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_type=EventType.CLICK,
            frame_idx=-1,
            pts_ms=0,
            confidence=0.5,
            detector_source=DetectorSource.CURSOR_TEMPLATE,
        )


def test_unknown_event_type_rejected() -> None:
    with pytest.raises(ValidationError):
        Event.model_validate(
            {
                "event_type": "explosion",
                "frame_idx": 1,
                "pts_ms": 33,
                "confidence": 0.5,
                "detector_source": "vlm",
            }
        )


def test_modifier_incompatible_with_event_type_rejected() -> None:
    # `button` is a click modifier; it is invalid on a scene transition.
    with pytest.raises(ValidationError):
        Event(
            event_type=EventType.SCENE_TRANSITION,
            modifiers=[Modifier.BUTTON],
            frame_idx=1,
            pts_ms=33,
            confidence=0.5,
            detector_source=DetectorSource.SCENE_DETECT,
        )


def test_duplicate_modifiers_rejected() -> None:
    with pytest.raises(ValidationError):
        Event(
            event_type=EventType.CLICK,
            modifiers=[Modifier.BUTTON, Modifier.BUTTON],
            frame_idx=1,
            pts_ms=33,
            confidence=0.5,
            detector_source=DetectorSource.CURSOR_TEMPLATE,
        )


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Event.model_validate(
            {
                "event_type": "click",
                "frame_idx": 1,
                "pts_ms": 33,
                "confidence": 0.5,
                "detector_source": "cursor_template",
                "unexpected": True,
            }
        )

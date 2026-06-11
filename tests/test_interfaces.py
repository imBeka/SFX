"""Provider interfaces — ABCs are abstract; stubs satisfy the contract end-to-end."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import ValidationError

from autosfx.interfaces.sfx_provider import (
    SFXProvider,
    SfxResolutionResult,
    StubLocalProvider,
)
from autosfx.interfaces.vision_provider import (
    CaptionEvent,
    StubVisionProvider,
    VideoSegmentRef,
    VisionProvider,
    VisionResult,
)
from autosfx.schemas.event import DetectorSource, Event, EventType, Modifier
from autosfx.schemas.license import LicenseSource
from autosfx.schemas.mapping import MappingProfile, MappingRule


def test_abstract_providers_cannot_instantiate() -> None:
    with pytest.raises(TypeError):
        SFXProvider()  # type: ignore[abstract]
    with pytest.raises(TypeError):
        VisionProvider()  # type: ignore[abstract]


def test_stub_sfx_resolves_event_via_profile() -> None:
    profile = MappingProfile(
        name="minimal",
        rules=[
            MappingRule(
                event_type=EventType.CLICK,
                modifiers=[Modifier.TOGGLE],
                sfx_category="ui_toggle",
                sound_id="toggle.flip",
            )
        ],
    )
    event = Event(
        event_type=EventType.CLICK,
        modifiers=[Modifier.TOGGLE],
        frame_idx=10,
        pts_ms=333,
        confidence=0.9,
        detector_source=DetectorSource.CURSOR_TEMPLATE,
    )
    result = asyncio.run(StubLocalProvider().resolve(event, profile))
    assert isinstance(result, SfxResolutionResult)
    assert result.sound_id == "toggle.flip"
    assert result.license.source is LicenseSource.LOCAL_PACK
    assert result.audio_ref.ref.startswith("local://")


def test_stub_vision_returns_result() -> None:
    result = asyncio.run(StubVisionProvider().classify("frame://1", None, "is this a modal?"))
    assert isinstance(result, VisionResult)
    assert 0.0 <= result.confidence <= 1.0


def test_stub_vision_caption_segment_returns_empty() -> None:
    segment = VideoSegmentRef(storage_key="video://1", start_ms=0, end_ms=2000)
    captions = asyncio.run(
        StubVisionProvider().caption_segment(segment, "describe diegetic sounds")
    )
    assert captions == []


def test_caption_event_round_trip() -> None:
    caption = CaptionEvent(
        taxonomy_tag="footsteps",
        start_ms=1000,
        end_ms=1800,
        description="footsteps on wood",
        confidence=0.7,
    )
    assert CaptionEvent.model_validate_json(caption.model_dump_json()) == caption


def test_segment_and_caption_reject_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        VideoSegmentRef(storage_key="video://1", start_ms=2000, end_ms=1000)
    with pytest.raises(ValidationError):
        CaptionEvent(
            taxonomy_tag="footsteps",
            start_ms=2000,
            end_ms=1000,
            description="x",
            confidence=0.5,
        )

"""LocalProvider resolution over a tmp pack + the default mapping profiles."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autosfx.errors import ErrorCode, ProviderError
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType, Modifier
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingProfile, MappingRule
from autosfx.sfx.default_mapping import default_mapping_config
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.pack import PackManifest, SoundEntry

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="test pack")

_PACK_SOUNDS: list[tuple[str, str, bool]] = [
    ("click.default", "click", False),
    ("click.button", "click", False),
    ("typing.tick", "typing", False),
    ("typing.loop", "typing", True),
    ("text.pop", "text_pop", False),
    ("transition.whoosh", "whoosh", False),
    ("transition.swell", "swell", False),
    ("ui.pop", "ui_pop", False),
    ("foley.generic", "foley_generic", True),
]


@pytest.fixture
def pack_dir(tmp_path: Path) -> Path:
    manifest = PackManifest(
        name="test",
        sounds=[
            SoundEntry(
                sound_id=sid,
                category=cat,
                file=f"{sid}.wav",
                duration_ms=500,
                loopable=loopable,
                default_gain_db=-1.0,
                license=_LICENSE,
            )
            for sid, cat, loopable in _PACK_SOUNDS
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest.model_dump(mode="json")))
    for sid, _, _ in _PACK_SOUNDS:
        (tmp_path / f"{sid}.wav").write_bytes(b"RIFF")
    return tmp_path


@pytest.fixture
def provider(pack_dir: Path) -> LocalProvider:
    return LocalProvider(pack_dir)


@pytest.fixture
def profile() -> MappingProfile:
    return default_mapping_config().get_profile()


def _event(
    event_type: EventType = EventType.CLICK,
    *,
    modifiers: list[Modifier] | None = None,
    family: EventFamily = EventFamily.SYMBOLIC,
    taxonomy_tag: str | None = None,
    pts_ms: int = 1000,
    end_pts_ms: int | None = None,
) -> Event:
    return Event(
        event_type=event_type,
        event_family=family,
        modifiers=modifiers or [],
        frame_idx=pts_ms // 33,
        pts_ms=pts_ms,
        end_frame_idx=end_pts_ms // 33 if end_pts_ms is not None else None,
        end_pts_ms=end_pts_ms,
        taxonomy_tag=taxonomy_tag,
        confidence=1.0,
        detector_source=DetectorSource.SCENE_DETECT,
    )


async def test_click_resolves_to_pack_sound(provider: LocalProvider, profile: MappingProfile):
    result = await provider.resolve(_event(), profile)
    assert result.sound_id == "click.default"
    assert result.category == "click"
    assert result.license == _LICENSE
    assert result.audio_ref.ref.endswith("click.default.wav")
    assert Path(result.audio_ref.ref).is_absolute()
    assert result.audio_ref.duration_ms == 500
    assert result.audio_ref.gain_db == -1.0


async def test_modifier_specificity_wins(provider: LocalProvider, profile: MappingProfile):
    result = await provider.resolve(_event(modifiers=[Modifier.BUTTON]), profile)
    assert result.sound_id == "click.button"


async def test_foley_tag_resolves_via_resolve_tag(provider: LocalProvider, profile: MappingProfile):
    event = _event(EventType.FOLEY, family=EventFamily.DIEGETIC, taxonomy_tag="water_pour")
    result = await provider.resolve(event, profile)
    # GENERATE rule falls back to the library's generic Foley bed in P3.
    assert result.sound_id == "foley.generic"
    assert result.audio_ref.duck is True  # diegetic cues duck the bed


async def test_unknown_foley_tag_falls_back_to_type_default(
    provider: LocalProvider, profile: MappingProfile
):
    event = _event(EventType.FOLEY, family=EventFamily.DIEGETIC, taxonomy_tag="unmapped_tag")
    result = await provider.resolve(event, profile)
    assert result.sound_id == "foley.generic"


async def test_unmappable_event_raises_resolution_failed(provider: LocalProvider):
    empty_profile = MappingProfile(name="empty", rules=[])
    with pytest.raises(ProviderError) as excinfo:
        await provider.resolve(_event(), empty_profile)
    assert excinfo.value.code is ErrorCode.SFX_RESOLUTION_FAILED
    assert excinfo.value.retryable is False


async def test_rule_with_unknown_sound_and_category_raises(pack_dir: Path):
    manifest = PackManifest(
        name="tiny",
        sounds=[
            SoundEntry(
                sound_id="click.default",
                category="click",
                file="click.default.wav",
                duration_ms=500,
                license=_LICENSE,
            )
        ],
    )
    provider = LocalProvider(pack_dir, manifest=manifest)
    profile = MappingProfile(
        name="p",
        rules=[MappingRule(event_type=EventType.HOVER, sfx_category="nonexistent")],
    )
    with pytest.raises(ProviderError) as excinfo:
        await provider.resolve(_event(EventType.HOVER), profile)
    assert excinfo.value.code is ErrorCode.SFX_RESOLUTION_FAILED


async def test_interval_event_gets_sustained_hints(
    provider: LocalProvider, profile: MappingProfile
):
    event = _event(EventType.TYPING, modifiers=[Modifier.PER_CHAR], pts_ms=1000, end_pts_ms=4000)
    result = await provider.resolve(event, profile)
    assert result.sound_id == "typing.loop"
    audio = result.audio_ref
    assert audio.target_duration_ms == 3000
    assert audio.loop is True  # manifest marks typing.loop loopable
    assert audio.duck is True  # sustained (>= 500 ms)
    assert audio.fade_in_ms == 30
    assert audio.fade_out_ms == 120


async def test_short_interval_non_loopable_pads_without_duck(
    provider: LocalProvider, profile: MappingProfile
):
    event = _event(
        EventType.SCENE_TRANSITION, modifiers=[Modifier.FADE], pts_ms=2000, end_pts_ms=2300
    )
    result = await provider.resolve(event, profile)
    assert result.sound_id == "transition.swell"
    audio = result.audio_ref
    assert audio.target_duration_ms == 300
    assert audio.loop is False
    assert audio.duck is False  # short symbolic interval doesn't duck


async def test_point_event_has_no_sustained_hints(provider: LocalProvider, profile: MappingProfile):
    result = await provider.resolve(_event(), profile)
    audio = result.audio_ref
    assert audio.target_duration_ms is None
    assert audio.loop is False
    assert audio.duck is False
    assert audio.fade_in_ms is None and audio.fade_out_ms is None

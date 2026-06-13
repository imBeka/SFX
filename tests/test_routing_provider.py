"""RoutingSfxProvider — GENERATE routing with graceful library fallback (no network)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autosfx.errors import ErrorCode, ProviderError
from autosfx.interfaces.sfx_provider import AudioRef, SFXProvider, SfxResolutionResult
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingProfile
from autosfx.sfx.default_mapping import default_mapping_config
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.pack import PackManifest, SoundEntry
from autosfx.sfx.routing import RoutingSfxProvider

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="test pack")
_PACK_SOUNDS = [
    ("click.default", "click", False),
    ("foley.generic", "foley_generic", True),
]


@pytest.fixture
def library(tmp_path: Path) -> LocalProvider:
    manifest = PackManifest(
        name="test",
        sounds=[
            SoundEntry(
                sound_id=sid,
                category=cat,
                file=f"{sid}.wav",
                duration_ms=500,
                loopable=loop,
                license=_LICENSE,
            )
            for sid, cat, loop in _PACK_SOUNDS
        ],
    )
    (tmp_path / "manifest.json").write_text(json.dumps(manifest.model_dump(mode="json")))
    for sid, _, _ in _PACK_SOUNDS:
        (tmp_path / f"{sid}.wav").write_bytes(b"RIFF")
    return LocalProvider(tmp_path)


@pytest.fixture
def profile() -> MappingProfile:
    return default_mapping_config().get_profile()


class _Generator(SFXProvider):
    name = "fake_gen"

    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail
        self.calls = 0

    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        self.calls += 1
        if self._fail:
            raise ProviderError("gen down", code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=True)
        return SfxResolutionResult(
            audio_ref=AudioRef(ref="/gen/cue.mp3", content_type="audio/mpeg"),
            license=LicenseInfo(source=LicenseSource.ELEVENLABS, terms="generated"),
            sound_id="elevenlabs.water_pour.abc",
            category="foley_generic",
        )


def _foley(tag: str = "water_pour") -> Event:
    return Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=30,
        pts_ms=1000,
        end_frame_idx=90,
        end_pts_ms=3000,
        taxonomy_tag=tag,
        confidence=0.9,
        detector_source=DetectorSource.VLM_CAPTION,
    )


def _click() -> Event:
    return Event(
        event_type=EventType.CLICK,
        frame_idx=0,
        pts_ms=0,
        confidence=1.0,
        detector_source=DetectorSource.CURSOR_TEMPLATE,
    )


async def test_generate_rule_routes_to_generator(library, profile) -> None:
    gen = _Generator()
    router = RoutingSfxProvider(library=library, generator=gen)
    result = await router.resolve(_foley(), profile)
    assert gen.calls == 1
    assert result.license.source is LicenseSource.ELEVENLABS


async def test_generator_failure_falls_back_to_library(library, profile) -> None:
    gen = _Generator(fail=True)
    router = RoutingSfxProvider(library=library, generator=gen)
    result = await router.resolve(_foley(), profile)
    assert gen.calls == 1
    # Cue is NOT dropped — it degrades to the library's generic Foley bed.
    assert result.sound_id == "foley.generic"
    assert result.license.source is LicenseSource.LOCAL_PACK


async def test_library_rule_never_calls_generator(library, profile) -> None:
    gen = _Generator()
    router = RoutingSfxProvider(library=library, generator=gen)
    result = await router.resolve(_click(), profile)
    assert gen.calls == 0
    assert result.sound_id == "click.default"


async def test_no_generator_is_pure_library(library, profile) -> None:
    router = RoutingSfxProvider(library=library)
    result = await router.resolve(_foley(), profile)
    assert result.license.source is LicenseSource.LOCAL_PACK


async def test_both_fail_propagates(profile) -> None:
    class _DeadLibrary(SFXProvider):
        name = "dead"

        async def resolve(self, event, profile):
            raise ProviderError("no sound", code=ErrorCode.SFX_RESOLUTION_FAILED, retryable=False)

    router = RoutingSfxProvider(library=_DeadLibrary(), generator=_Generator(fail=True))
    with pytest.raises(ProviderError) as exc:
        await router.resolve(_foley(), profile)
    assert exc.value.code is ErrorCode.SFX_RESOLUTION_FAILED

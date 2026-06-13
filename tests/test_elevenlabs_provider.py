"""ElevenLabsProvider — generation, caching, AudioRef shape, error mapping (no network)."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from autosfx.errors import ErrorCode, ProviderError
from autosfx.providers.elevenlabs import ElevenLabsProvider
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.schemas.license import LicenseSource
from autosfx.schemas.mapping import MappingProfile, MappingRule, ResolutionMode

_MP3 = b"ID3\x04\x00fake-mp3-bytes"


def _generate_profile() -> MappingProfile:
    return MappingProfile(
        name="p",
        rules=[
            MappingRule(
                event_type=EventType.FOLEY,
                taxonomy_tag="water_pour",
                sfx_category="foley_generic",
                resolution_mode=ResolutionMode.GENERATE,
            ),
            MappingRule(event_type=EventType.FOLEY, sfx_category="foley_generic"),
        ],
    )


def _foley_event(*, pts_ms: int = 1000, end_pts_ms: int | None = 4000) -> Event:
    return Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=pts_ms // 33,
        pts_ms=pts_ms,
        end_frame_idx=end_pts_ms // 33 if end_pts_ms is not None else None,
        end_pts_ms=end_pts_ms,
        taxonomy_tag="water_pour",
        description="liquid pouring into a glass",
        confidence=0.9,
        detector_source=DetectorSource.VLM_CAPTION,
    )


class _Handler:
    """Counts requests and returns a scripted response (or status)."""

    def __init__(self, *, status: int = 200, content: bytes = _MP3) -> None:
        self.status = status
        self.content = content
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status >= 400:
            return httpx.Response(self.status, text="error detail")
        return httpx.Response(self.status, content=self.content)


def _provider(
    handler: _Handler, cache_dir: Path, *, api_key: str | None = "k"
) -> ElevenLabsProvider:
    return ElevenLabsProvider(api_key, cache_dir=cache_dir, transport=httpx.MockTransport(handler))


async def test_generate_writes_cache_and_builds_audio_ref(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    result = await provider.resolve(_foley_event(), _generate_profile())

    audio = result.audio_ref
    assert Path(audio.ref).is_file()
    assert Path(audio.ref).read_bytes() == _MP3
    assert audio.content_type == "audio/mpeg"
    assert audio.sample_rate == 44100
    assert audio.target_duration_ms == 3000  # interval 1000..4000
    assert audio.duration_ms == 3000  # cue generated at the matched length
    assert audio.loop is False
    assert audio.duck is True  # diegetic
    assert audio.fade_in_ms == 30 and audio.fade_out_ms == 120
    assert result.license.source is LicenseSource.ELEVENLABS
    assert result.sound_id.startswith("elevenlabs.water_pour.")
    await provider.aclose()


async def test_request_body_and_header(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    await provider.resolve(_foley_event(), _generate_profile())

    req = handler.requests[0]
    assert req.headers["xi-api-key"] == "k"
    import json

    body = json.loads(req.content)
    assert body["text"] == "liquid pouring into a glass"
    assert body["duration_seconds"] == 3.0
    assert body["prompt_influence"] == 0.3
    await provider.aclose()


async def test_cache_hit_skips_second_http_call(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    profile = _generate_profile()
    await provider.resolve(_foley_event(), profile)
    await provider.resolve(_foley_event(), profile)
    assert len(handler.requests) == 1
    await provider.aclose()


async def test_long_interval_clamps_duration(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    event = _foley_event(pts_ms=0, end_pts_ms=60_000)  # 60 s
    await provider.resolve(event, _generate_profile())
    import json

    assert json.loads(handler.requests[0].content)["duration_seconds"] == 22.0
    await provider.aclose()


async def test_point_event_uses_default_duration(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    event = _foley_event(pts_ms=1000, end_pts_ms=None)
    result = await provider.resolve(event, _generate_profile())
    import json

    assert json.loads(handler.requests[0].content)["duration_seconds"] == 1.0
    assert result.audio_ref.target_duration_ms is None
    await provider.aclose()


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (429, ErrorCode.PROVIDER_QUOTA, True),
        (401, ErrorCode.PROVIDER_UNAVAILABLE, False),
        (503, ErrorCode.PROVIDER_UNAVAILABLE, True),
    ],
)
async def test_http_error_mapping(
    tmp_path: Path, status: int, code: ErrorCode, retryable: bool
) -> None:
    provider = _provider(_Handler(status=status), tmp_path)
    with pytest.raises(ProviderError) as exc:
        await provider.resolve(_foley_event(), _generate_profile())
    assert exc.value.code is code
    assert exc.value.retryable is retryable
    await provider.aclose()


async def test_missing_key_raises_non_retryable(tmp_path: Path) -> None:
    provider = _provider(_Handler(), tmp_path, api_key=None)
    with pytest.raises(ProviderError) as exc:
        await provider.resolve(_foley_event(), _generate_profile())
    assert exc.value.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is False
    await provider.aclose()


async def test_library_rule_rejected(tmp_path: Path) -> None:
    handler = _Handler()
    provider = _provider(handler, tmp_path)
    # A click matches only a LIBRARY rule — ElevenLabs must refuse to serve it.
    library_profile = MappingProfile(
        name="lib",
        rules=[MappingRule(event_type=EventType.CLICK, sfx_category="click")],
    )
    event = Event(
        event_type=EventType.CLICK,
        frame_idx=0,
        pts_ms=0,
        confidence=1.0,
        detector_source=DetectorSource.SCENE_DETECT,
    )
    with pytest.raises(ProviderError) as exc:
        await provider.resolve(event, library_profile)
    assert exc.value.code is ErrorCode.SFX_RESOLUTION_FAILED
    assert len(handler.requests) == 0
    await provider.aclose()

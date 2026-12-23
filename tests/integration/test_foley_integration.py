"""Integration: live Gemini captioning + ElevenLabs generation over fixture media.

Marked `integration` and auto-skipping when the relevant API key is missing/empty, when the
fixture media or bundled pack is absent, or when neither a local ffmpeg nor Docker is
available. Excluded from the default CI run — these tests make real, billed API calls.

Scenarios:
1. Gemini captioning of no_cursor.mp4 (shots/motion from the deterministic pass) → assert
   every emitted event is a well-formed diegetic FOLEY event within the video bounds.
2. ElevenLabs generation + render: a synthetic FOLEY event resolved through the routing
   provider (ElevenLabs generator, local-pack fallback) → three outputs + ELEVENLABS
   provenance + a cached mp3.
3. Full chain (both keys): caption → foley events → render.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from autosfx.config import Settings
from autosfx.detect import detect_events
from autosfx.foley.engine import detect_foley_events
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import probe
from autosfx.providers.elevenlabs import ElevenLabsProvider
from autosfx.providers.gemini import GeminiProvider
from autosfx.render.engine import render
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.schemas.license import LicenseSource
from autosfx.sfx.default_mapping import default_mapping_config
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.pack import BUNDLED_PACK_DIR, load_pack
from autosfx.sfx.routing import RoutingSfxProvider

pytestmark = pytest.mark.integration

_REPO = Path(__file__).resolve().parents[2]
_MEDIA = _REPO / "fixtures" / "media"


def _local_ffmpeg_ok() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _runner_or_skip() -> FfmpegRunner:
    if _local_ffmpeg_ok():
        return FfmpegRunner(mode="local")
    if _docker_ok():
        return FfmpegRunner(mode="docker")
    pytest.skip("neither a local ffmpeg nor a running Docker daemon is available")


def _fixture_or_skip(name: str) -> Path:
    path = _MEDIA / name
    if not path.exists():
        pytest.skip(f"missing fixture {name}; run fixtures/generate_fixtures.sh")
    return path


def _pack_or_skip() -> LocalProvider:
    if not (BUNDLED_PACK_DIR / "manifest.json").exists():
        pytest.skip("bundled SFX pack not found; run scripts/build_sfx_pack.py")
    return LocalProvider(BUNDLED_PACK_DIR, manifest=load_pack(BUNDLED_PACK_DIR))


def _gemini_key_or_skip() -> str:
    key = (Settings().gemini_api_key or "").strip()
    if not key:
        pytest.skip("AUTOSFX_GEMINI_API_KEY is not set")
    return key


def _elevenlabs_key_or_skip() -> str:
    key = (Settings().elevenlabs_api_key or "").strip()
    if not key:
        pytest.skip("AUTOSFX_ELEVENLABS_API_KEY is not set")
    return key


def _assert_valid_foley(events: list[Event], video_duration_ms: int) -> None:
    for ev in events:
        assert ev.event_type is EventType.FOLEY
        assert ev.event_family is EventFamily.DIEGETIC
        assert ev.detector_source is DetectorSource.VLM_CAPTION
        assert ev.taxonomy_tag
        assert 0 <= ev.pts_ms <= video_duration_ms
        if ev.end_pts_ms is not None:
            assert ev.pts_ms <= ev.end_pts_ms <= video_duration_ms


async def test_gemini_captions_no_cursor_fixture() -> None:
    key = _gemini_key_or_skip()
    runner = _runner_or_skip()
    video = _fixture_or_skip("no_cursor.mp4")

    detection = detect_events(str(video))
    info = await probe(runner, str(video))
    fps = info.avg_fps or 30.0
    duration_ms = info.duration_ms or 0

    provider = GeminiProvider(key)
    events = await detect_foley_events(
        str(video),
        shots=detection.shots,
        motion=detection.motion,
        provider=provider,
        fps=fps,
    )
    # The model may legitimately find no diegetic sounds in this clip; whatever it returns
    # must be well-formed.
    _assert_valid_foley(events, duration_ms)


async def test_elevenlabs_generation_and_render(tmp_path: Path) -> None:
    key = _elevenlabs_key_or_skip()
    runner = _runner_or_skip()
    video = _fixture_or_skip("no_cursor.mp4")
    library = _pack_or_skip()

    info = await probe(runner, str(video))
    duration_ms = info.duration_ms or 0
    if duration_ms < 1500:
        pytest.skip("fixture too short for a Foley interval event")
    end_ms = min(1500, duration_ms - 50)

    foley = Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=15,
        pts_ms=500,
        end_frame_idx=int(end_ms / 1000 * (info.avg_fps or 30.0)),
        end_pts_ms=end_ms,
        taxonomy_tag="water_pour",
        description="water pouring into a glass, clean and isolated",
        confidence=0.9,
        detector_source=DetectorSource.VLM_CAPTION,
    )

    generator = ElevenLabsProvider(key, cache_dir=str(tmp_path / "gen-cache"))
    provider = RoutingSfxProvider(library=library, generator=generator)
    try:
        result = await render(
            video_path=str(video),
            events=[foley],
            profile=default_mapping_config().get_profile(),
            provider=provider,
            runner=runner,
            out_dir=str(tmp_path / "out"),
        )
    finally:
        await generator.aclose()

    assert all(
        Path(p).is_file()
        for p in (result.combined_path, result.full_mix_path, result.sfx_stem_path)
    )
    sources = {p.provider for p in result.provenance}
    assert LicenseSource.ELEVENLABS in sources
    cached = list((tmp_path / "gen-cache").glob("*.mp3"))
    assert cached, "expected a generated cue to be cached"


async def test_full_chain_caption_then_render(tmp_path: Path) -> None:
    gemini_key = _gemini_key_or_skip()
    elevenlabs_key = _elevenlabs_key_or_skip()
    runner = _runner_or_skip()
    video = _fixture_or_skip("no_cursor.mp4")
    library = _pack_or_skip()

    detection = detect_events(str(video))
    info = await probe(runner, str(video))
    fps = info.avg_fps or 30.0

    events = await detect_foley_events(
        str(video),
        shots=detection.shots,
        motion=detection.motion,
        provider=GeminiProvider(gemini_key),
        fps=fps,
    )
    generator = ElevenLabsProvider(elevenlabs_key, cache_dir=str(tmp_path / "gen-cache"))
    provider = RoutingSfxProvider(library=library, generator=generator)
    try:
        result = await render(
            video_path=str(video),
            events=events,
            profile=default_mapping_config().get_profile(),
            provider=provider,
            runner=runner,
            out_dir=str(tmp_path / "out"),
        )
    finally:
        await generator.aclose()

    assert Path(result.combined_path).is_file()

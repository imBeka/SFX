"""Integration: real ffmpeg render over fixture media + the bundled sound pack.

Marked `integration` and auto-skipping when neither a local ffmpeg nor Docker is available,
or when the fixture media / bundled pack is absent. Excluded from the default CI run.

Two scenarios:
1. cursor.mp4 — has cursor events (clicks, text); no original audio stream (exercises the
   anullsrc silence bed). Uses the bundled SFX pack with the `accents` default profile.
2. no_cursor.mp4 — has a fade transition (interval event → swell loop, duck path) plus a
   synthetic FOLEY diegetic interval event injected to exercise the loop/duck path.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import probe
from autosfx.render.engine import render
from autosfx.schemas.event import DetectorSource, Event, EventFamily, EventType
from autosfx.sfx.default_mapping import default_mapping_config
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.pack import BUNDLED_PACK_DIR, load_pack

pytestmark = pytest.mark.integration

_REPO = Path(__file__).resolve().parents[2]
_MEDIA = _REPO / "fixtures" / "media"
_GOLDEN = _REPO / "fixtures" / "golden"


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
        pytest.skip(
            "bundled SFX pack not found; run: "
            "AUTOSFX_ELEVENLABS_API_KEY=... uv run python scripts/build_sfx_pack.py"
        )
    return LocalProvider(BUNDLED_PACK_DIR, manifest=load_pack(BUNDLED_PACK_DIR))


def _events_from_golden(name: str) -> list[Event]:
    data = json.loads((_GOLDEN / name).read_text())
    events = []
    for e in data["events"]:
        events.append(
            Event(
                event_type=EventType(e["event_type"]),
                modifiers=e.get("modifiers", []),
                event_family=EventFamily(e.get("event_family", "symbolic")),
                frame_idx=e["frame_idx"],
                pts_ms=e["pts_ms"],
                end_frame_idx=e.get("end_frame_idx"),
                end_pts_ms=e.get("end_pts_ms"),
                intensity=e.get("intensity"),
                taxonomy_tag=e.get("taxonomy_tag"),
                confidence=e.get("confidence", 1.0),
                detector_source=DetectorSource(e.get("detector_source", "scene_detect")),
            )
        )
    return events


async def test_render_cursor_fixture(tmp_path: Path) -> None:
    runner = _runner_or_skip()
    provider = _pack_or_skip()
    video = _fixture_or_skip("cursor.mp4")
    events = _events_from_golden("cursor.events.json")
    profile = default_mapping_config().get_profile()

    result = await render(
        video_path=str(video),
        events=events,
        profile=profile,
        provider=provider,
        runner=runner,
        out_dir=str(tmp_path / "out"),
    )

    assert Path(result.combined_path).is_file()
    assert Path(result.full_mix_path).is_file()
    assert Path(result.sfx_stem_path).is_file()

    combined_info = await probe(runner, result.combined_path)
    source_info = await probe(runner, str(video))
    assert combined_info.video_codec is not None
    assert combined_info.has_audio
    assert abs((combined_info.duration_ms or 0) - (source_info.duration_ms or 0)) < 150

    stem_info = await probe(runner, result.sfx_stem_path)
    assert stem_info.has_audio
    assert stem_info.video_codec is None


async def test_render_no_cursor_with_foley_interval(tmp_path: Path) -> None:
    runner = _runner_or_skip()
    provider = _pack_or_skip()
    video = _fixture_or_skip("no_cursor.mp4")
    events = _events_from_golden("no_cursor.events.json")

    # Inject a synthetic diegetic FOLEY interval event (exercises loop/duck path).
    foley = Event(
        event_type=EventType.FOLEY,
        event_family=EventFamily.DIEGETIC,
        frame_idx=60,
        pts_ms=2000,
        end_frame_idx=120,
        end_pts_ms=4000,
        taxonomy_tag="foley_generic",
        confidence=0.85,
        detector_source=DetectorSource.OPTICAL_FLOW,
    )
    events = [*events, foley]

    profile = default_mapping_config().get_profile()
    result = await render(
        video_path=str(video),
        events=events,
        profile=profile,
        provider=provider,
        runner=runner,
        out_dir=str(tmp_path / "out"),
    )

    assert all(
        Path(p).is_file()
        for p in (result.combined_path, result.full_mix_path, result.sfx_stem_path)
    )
    combined_info = await probe(runner, result.combined_path)
    source_info = await probe(runner, str(video))
    assert abs((combined_info.duration_ms or 0) - (source_info.duration_ms or 0)) < 150
    duck_cues = [c for c in result.cues if c.duck]
    assert duck_cues, "expected at least the FOLEY cue to set duck=True"

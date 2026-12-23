"""Integration: real ffprobe/ffmpeg over the fixture media.

Marked `integration` and auto-skipping when neither a local ffmpeg nor a running Docker daemon
is available, or when the fixture media has not been generated yet
(`fixtures/generate_fixtures.sh`). Excluded from the default `-m "not integration"` CI run.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.normalize import normalize_to_cfr
from autosfx.media.probe import probe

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


def _fixture_or_skip(name: str) -> str:
    path = _MEDIA / name
    if not path.exists():
        pytest.skip(f"missing fixture {name}; run fixtures/generate_fixtures.sh")
    return str(path)


async def test_probe_cfr_fixture() -> None:
    runner = _runner_or_skip()
    info = await probe(runner, _fixture_or_skip("cfr_30fps.mp4"))
    assert info.width and info.width > 0
    assert info.height and info.height > 0
    assert info.duration_ms and info.duration_ms > 0
    assert info.is_vfr is False


async def test_normalize_produces_cfr(tmp_path: Path) -> None:
    runner = _runner_or_skip()
    src = _fixture_or_skip("vfr_sample.mp4")
    dst = tmp_path / "normalized.mp4"

    info = await normalize_to_cfr(runner, src, str(dst), fps=30)
    assert dst.exists()
    assert info.is_vfr is False

    # Independently re-probe the output to confirm it really is CFR.
    reprobed = await probe(runner, str(dst))
    assert reprobed.is_vfr is False

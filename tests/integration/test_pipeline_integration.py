"""Integration: the full worker pipeline over fixture media with real normalize + detect + render.

Runs `Pipeline.run()` end to end with the production `detect_stage`/`render_stage` defaults,
real `normalize_to_cfr`, and a real `FfmpegRunner` — but with no API keys, so Foley auto-skips
to CV-only and the bundled LocalProvider serves cues. Verifies a job walks to DONE, delivers the
combined sound-effected video, and persists all three outputs.

Marked `integration`; auto-skips when ffmpeg/Docker, the fixture, or the bundled pack is absent.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from autosfx.config import Settings
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import probe
from autosfx.queue.job_store import IngestMeta, JobStore
from autosfx.schemas.job import Job, JobStatus, OutputKind
from autosfx.sfx.pack import BUNDLED_PACK_DIR
from autosfx.worker.pipeline import Pipeline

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


def _pack_or_skip() -> None:
    if not (BUNDLED_PACK_DIR / "manifest.json").exists():
        pytest.skip("bundled SFX pack not found; run scripts/build_sfx_pack.py")


class _FixtureTransport:
    """Transport whose `download` copies a real fixture so normalize/detect get valid input.

    `send_video` copies the delivered file into a persistent dir (the pipeline deletes its
    temp work dir on return, just as aiogram uploads the bytes before that happens).
    """

    def __init__(self, fixture: Path, keep_dir: Path) -> None:
        self._fixture = fixture
        self._keep_dir = keep_dir
        self.sent_videos: list[tuple[int, str, str | None]] = []
        self.messages: list[tuple[int, str]] = []

    async def download(self, file_id: str, dest_path: str) -> None:
        shutil.copyfile(self._fixture, dest_path)

    async def send_video(
        self,
        chat_id: int,
        path: str,
        *,
        caption: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> Any:
        kept = self._keep_dir / Path(path).name
        shutil.copyfile(path, kept)
        self.sent_videos.append((chat_id, str(kept), caption))
        return SimpleNamespace(message_id=-1)

    async def send_message(self, chat_id: int, text: str) -> Any:
        self.messages.append((chat_id, text))
        return SimpleNamespace(message_id=len(self.messages))

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any:
        return True


async def test_full_pipeline_delivers_combined(redis, fake_storage, tmp_path: Path) -> None:
    runner = _runner_or_skip()
    fixture = _fixture_or_skip("no_cursor.mp4")
    _pack_or_skip()

    # No keys → Foley auto-skips to CV-only; bundled LocalProvider serves cues.
    settings = Settings(
        _env_file=None,
        gemini_api_key=None,
        elevenlabs_api_key=None,
        progress_min_interval_seconds=0.0,
    )
    transport = _FixtureTransport(fixture, keep_dir=tmp_path)
    store = JobStore(redis, namespace=settings.queue_namespace)
    await store.save(Job(job_id="pi1", chat_id=9, status=JobStatus.QUEUED))
    await store.save_meta(
        "pi1", IngestMeta(file_id="fid", file_name="no_cursor.mp4", mime_type="video/mp4")
    )

    pipeline = Pipeline(
        storage=fake_storage,
        job_store=store,
        runner=runner,
        transport=transport,
        settings=settings,
    )
    job = await pipeline.run("pi1")

    assert job.status is JobStatus.DONE

    reloaded = await store.load("pi1")
    assert reloaded is not None
    assert {o.kind for o in reloaded.outputs} == {
        OutputKind.COMBINED,
        OutputKind.FULL_MIX_AUDIO,
        OutputKind.SFX_STEM,
    }
    assert all(o.media.storage_key.startswith("outputs/pi1/") for o in reloaded.outputs)

    # Combined video was delivered and is a playable file with an audio track.
    assert len(transport.sent_videos) == 1
    _chat, sent_path, _caption = transport.sent_videos[0]
    assert sent_path.endswith("combined.mp4")
    info = await probe(runner, sent_path)
    assert info.has_audio
    assert info.duration_ms is not None and info.duration_ms > 0

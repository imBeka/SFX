"""Render orchestrator with a fake FfmpegRunner (no ffmpeg execution)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autosfx.errors import RenderError
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import MediaInfo
from autosfx.render.engine import render
from autosfx.render.filtergraph import (
    COMBINED_FILENAME,
    FULL_MIX_FILENAME,
    SFX_STEM_FILENAME,
)
from autosfx.schemas.event import DetectorSource, Event, EventType
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingProfile, MappingRule
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.pack import PackManifest, SoundEntry

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="test")
_INFO = MediaInfo(duration_ms=10_000)  # no audio stream


class FakeRunner(FfmpegRunner):
    """Records the command and fakes a successful render by touching the outputs."""

    def __init__(self, out_dir: Path, *, returncode: int = 0, touch_outputs: bool = True) -> None:
        super().__init__(mode="local")
        self.out_dir = out_dir
        self.returncode = returncode
        self.touch_outputs = touch_outputs
        self.commands: list[list[str]] = []

    async def run(self, cmd: list[str], *, timeout: float | None = None) -> tuple[int, str, str]:
        self.commands.append(cmd)
        if self.touch_outputs:
            for name in (COMBINED_FILENAME, FULL_MIX_FILENAME, SFX_STEM_FILENAME):
                (self.out_dir / name).write_bytes(b"x")
        return (self.returncode, "", "fake stderr")


@pytest.fixture
def pack_dir(tmp_path: Path) -> Path:
    pack = tmp_path / "pack"
    pack.mkdir()
    manifest = PackManifest(
        name="test",
        sounds=[
            SoundEntry(
                sound_id="click.default",
                category="click",
                file="click.default.wav",
                duration_ms=400,
                license=_LICENSE,
            )
        ],
    )
    (pack / "manifest.json").write_text(json.dumps(manifest.model_dump(mode="json")))
    (pack / "click.default.wav").write_bytes(b"RIFF")
    return pack


@pytest.fixture
def profile() -> MappingProfile:
    # Only CLICK is mapped, so HOVER events are unresolvable and must be skipped.
    return MappingProfile(
        name="clicks_only",
        rules=[MappingRule(event_type=EventType.CLICK, sfx_category="click")],
    )


def _event(event_type: EventType, pts_ms: int) -> Event:
    return Event(
        event_type=event_type,
        frame_idx=pts_ms // 33,
        pts_ms=pts_ms,
        confidence=1.0,
        detector_source=DetectorSource.CURSOR_TEMPLATE,
    )


async def test_render_happy_path(tmp_path: Path, pack_dir: Path, profile: MappingProfile):
    out_dir = tmp_path / "out"
    runner = FakeRunner(out_dir)
    events = [
        _event(EventType.CLICK, 1000),
        _event(EventType.HOVER, 2000),  # unmappable -> skipped
        _event(EventType.CLICK, 5000),
    ]

    result = await render(
        video_path=str(tmp_path / "video.mp4"),
        events=events,
        profile=profile,
        provider=LocalProvider(pack_dir),
        runner=runner,
        out_dir=str(out_dir),
        video_info=_INFO,
    )

    assert result.skipped_event_indices == [1]
    assert [c.event_index for c in result.cues] == [0, 2]
    assert events[0].sfx_resolution is not None
    assert events[0].sfx_resolution.sound_id == "click.default"
    assert events[0].sfx_resolution.provider is LicenseSource.LOCAL_PACK
    assert events[1].sfx_resolution is None
    assert [p.event_index for p in result.provenance] == [0, 2]
    assert all(p.license == _LICENSE for p in result.provenance)
    assert Path(result.combined_path).is_file()
    assert Path(result.full_mix_path).is_file()
    assert Path(result.sfx_stem_path).is_file()
    assert len(runner.commands) == 1
    assert runner.commands[0][0] == "ffmpeg"


async def test_render_fails_on_nonzero_rc(tmp_path: Path, pack_dir: Path, profile: MappingProfile):
    runner = FakeRunner(tmp_path / "out", returncode=1)
    with pytest.raises(RenderError, match="rc=1"):
        await render(
            video_path=str(tmp_path / "video.mp4"),
            events=[_event(EventType.CLICK, 1000)],
            profile=profile,
            provider=LocalProvider(pack_dir),
            runner=runner,
            out_dir=str(tmp_path / "out"),
            video_info=_INFO,
        )


async def test_render_fails_on_missing_output(
    tmp_path: Path, pack_dir: Path, profile: MappingProfile
):
    runner = FakeRunner(tmp_path / "out", touch_outputs=False)
    with pytest.raises(RenderError, match="no output"):
        await render(
            video_path=str(tmp_path / "video.mp4"),
            events=[_event(EventType.CLICK, 1000)],
            profile=profile,
            provider=LocalProvider(pack_dir),
            runner=runner,
            out_dir=str(tmp_path / "out"),
            video_info=_INFO,
        )


async def test_render_requires_known_duration(
    tmp_path: Path, pack_dir: Path, profile: MappingProfile
):
    with pytest.raises(RenderError, match="unknown duration"):
        await render(
            video_path=str(tmp_path / "video.mp4"),
            events=[],
            profile=profile,
            provider=LocalProvider(pack_dir),
            runner=FakeRunner(tmp_path / "out"),
            out_dir=str(tmp_path / "out"),
            video_info=MediaInfo(),
        )


async def test_render_with_no_events_still_produces_outputs(
    tmp_path: Path, pack_dir: Path, profile: MappingProfile
):
    out_dir = tmp_path / "out"
    result = await render(
        video_path=str(tmp_path / "video.mp4"),
        events=[],
        profile=profile,
        provider=LocalProvider(pack_dir),
        runner=FakeRunner(out_dir),
        out_dir=str(out_dir),
        video_info=_INFO,
    )
    assert result.cues == []
    assert result.provenance == []
    assert Path(result.sfx_stem_path).is_file()

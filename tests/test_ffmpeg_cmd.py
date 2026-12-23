"""ffmpeg/ffprobe command building for both docker and local modes (no execution)."""

from __future__ import annotations

from autosfx.media.ffmpeg import FfmpegRunner


def test_local_probe_cmd_calls_binary_directly() -> None:
    cmd = FfmpegRunner(mode="local").build_probe_cmd("/tmp/a.mp4")
    assert cmd[0] == "ffprobe"
    assert "/tmp/a.mp4" in cmd
    assert "docker" not in cmd


def test_docker_probe_cmd_wraps_in_docker_run() -> None:
    cmd = FfmpegRunner(mode="docker", docker_image="img:1").build_probe_cmd("/tmp/a.mp4")
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert cmd[cmd.index("--entrypoint") + 1] == "ffprobe"
    assert "img:1" in cmd
    assert "/tmp:/tmp" in cmd  # parent dir bind-mounted at same path


def test_local_normalize_cmd_forces_cfr() -> None:
    cmd = FfmpegRunner(mode="local").build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30)
    assert cmd[0] == "ffmpeg"
    assert cmd[cmd.index("-fps_mode") + 1] == "cfr"
    assert cmd[cmd.index("-r") + 1] == "30"
    assert cmd[-1].endswith("/out/b.mp4")


def test_local_normalize_cmd_includes_scale_filter() -> None:
    cmd = FfmpegRunner(mode="local").build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30)
    assert "-vf" in cmd
    vf = cmd[cmd.index("-vf") + 1]
    assert "scale=trunc(iw/2)*2:trunc(ih/2)*2" in vf


def test_local_normalize_cmd_rotation_90_prepends_transpose() -> None:
    cmd = FfmpegRunner(mode="local").build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30, rotation=90)
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "transpose=1,scale=trunc(iw/2)*2:trunc(ih/2)*2"


def test_local_normalize_cmd_rotation_270_prepends_transpose() -> None:
    runner = FfmpegRunner(mode="local")
    cmd = runner.build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30, rotation=270)
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "transpose=2,scale=trunc(iw/2)*2:trunc(ih/2)*2"


def test_local_normalize_cmd_rotation_180_prepends_flip() -> None:
    runner = FfmpegRunner(mode="local")
    cmd = runner.build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30, rotation=180)
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "hflip,vflip,scale=trunc(iw/2)*2:trunc(ih/2)*2"


def test_local_normalize_cmd_rotation_0_no_transpose() -> None:
    cmd = FfmpegRunner(mode="local").build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 30, rotation=0)
    vf = cmd[cmd.index("-vf") + 1]
    assert vf == "scale=trunc(iw/2)*2:trunc(ih/2)*2"


def test_docker_normalize_mounts_both_dirs() -> None:
    cmd = FfmpegRunner(mode="docker").build_normalize_cmd("/in/a.mp4", "/out/b.mp4", 24)
    assert "/in:/in" in cmd
    assert "/out:/out" in cmd
    assert cmd[cmd.index("--entrypoint") + 1] == "ffmpeg"
    assert cmd[cmd.index("-r") + 1] == "24"

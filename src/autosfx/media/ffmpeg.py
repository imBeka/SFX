"""ffmpeg / ffprobe invocation with a docker|local mode switch.

`local` mode calls the binaries directly (the worker image ships ffmpeg). `docker` mode wraps
each call in `docker run <image>` so host dev works without a local ffmpeg install — mirroring
`fixtures/generate_fixtures.sh`. In docker mode the parent directory of every path argument is
bind-mounted at the same absolute path, so the in-container paths match the host paths.

Command building is pure (`build_probe_cmd` / `build_normalize_cmd`) and unit-tested without
ever executing a process; `run()` is the only method that spawns a subprocess.
"""

from __future__ import annotations

import asyncio
import os

from autosfx.config import Settings
from autosfx.errors import ErrorCode, MediaError


class FfmpegRunner:
    """Builds and runs ffprobe/ffmpeg argv, either locally or via `docker run`."""

    def __init__(
        self, *, mode: str = "docker", docker_image: str = "jrottenberg/ffmpeg:6.1-alpine"
    ) -> None:
        self._mode = mode
        self._image = docker_image

    @classmethod
    def from_settings(cls, settings: Settings) -> FfmpegRunner:
        return cls(mode=settings.ffmpeg_mode, docker_image=settings.ffmpeg_docker_image)

    @property
    def mode(self) -> str:
        return self._mode

    def build_probe_cmd(self, path: str) -> list[str]:
        path = os.path.abspath(path)
        args = [
            "-v",
            "error",
            "-hide_banner",
            "-of",
            "json",
            "-show_format",
            "-show_streams",
            path,
        ]
        return self._wrap("ffprobe", args, mount_paths=[path])

    def build_normalize_cmd(self, src: str, dst: str, fps: int, *, rotation: int = 0) -> list[str]:
        src = os.path.abspath(src)
        dst = os.path.abspath(dst)
        # Build explicit vf: rotate first (if needed), then round to even dims for yuv420p.
        # We handle rotation explicitly rather than relying on ffmpeg's autorotate, which
        # behaves inconsistently across distro-packaged builds when a vf chain is present.
        vf_parts: list[str] = []
        r = rotation % 360
        if r == 90:
            vf_parts.append("transpose=1")
        elif r == 270:
            vf_parts.append("transpose=2")
        elif r == 180:
            vf_parts.append("hflip,vflip")
        vf_parts.append("scale=trunc(iw/2)*2:trunc(ih/2)*2")
        args = [
            "-y",
            "-hide_banner",
            "-noautorotate",
            "-i",
            src,
            "-r",
            str(fps),
            "-fps_mode",
            "cfr",
            "-vf",
            ",".join(vf_parts),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            dst,
        ]
        return self._wrap("ffmpeg", args, mount_paths=[src, dst])

    def build_render_cmd(self, args: list[str], *, paths: list[str]) -> list[str]:
        """Wrap a fully composed ffmpeg arg list; `paths` = every input/output file to mount."""

        return self._wrap("ffmpeg", args, mount_paths=[os.path.abspath(p) for p in paths])

    def _wrap(self, tool: str, args: list[str], *, mount_paths: list[str]) -> list[str]:
        if self._mode == "local":
            return [tool, *args]
        mounts: list[str] = []
        seen: set[str] = set()
        for path in mount_paths:
            parent = os.path.dirname(os.path.abspath(path)) or "/"
            if parent not in seen:
                seen.add(parent)
                mounts += ["-v", f"{parent}:{parent}"]
        return ["docker", "run", "--rm", *mounts, "--entrypoint", tool, self._image, *args]

    async def run(self, cmd: list[str], *, timeout: float | None = None) -> tuple[int, str, str]:
        """Run `cmd`, returning (returncode, stdout, stderr). Raises MediaError on timeout."""

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise MediaError(
                f"command timed out after {timeout}s",
                code=ErrorCode.TIMEOUT,
                retryable=True,
            ) from None
        return (
            proc.returncode if proc.returncode is not None else -1,
            out.decode("utf-8", "replace"),
            err.decode("utf-8", "replace"),
        )


__all__ = ["FfmpegRunner"]

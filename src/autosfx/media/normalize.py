"""Normalize media to constant frame rate (CFR).

The deepest technical risk in this project is VFR/timestamp drift (roadmap §6); P1 lays the
foundation by converting every input to CFR before detection. The original is retained
elsewhere for the eventual final mux — this only produces the CFR copy used for timing.

After encoding we re-probe the output and assert it is genuinely CFR, so a silent VFR
passthrough fails loudly instead of corrupting downstream timestamps.
"""

from __future__ import annotations

from autosfx.errors import ErrorCode, MediaError
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import MediaInfo, probe


async def normalize_to_cfr(
    runner: FfmpegRunner,
    src: str,
    dst: str,
    *,
    fps: int,
    timeout: float | None = 600.0,
) -> MediaInfo:
    """Transcode `src` to CFR at `fps` into `dst`; return the re-probed `MediaInfo`.

    Raises `MediaError(NORMALIZE_FAILED)` if ffmpeg fails or the output is not CFR.
    """

    src_info = await probe(runner, src)
    cmd = runner.build_normalize_cmd(src, dst, fps, rotation=src_info.rotation)
    rc, _out, err = await runner.run(cmd, timeout=timeout)
    if rc != 0:
        raise MediaError(
            f"ffmpeg normalize failed (rc={rc}): {err.strip()}",
            code=ErrorCode.NORMALIZE_FAILED,
        )

    info = await probe(runner, dst)
    if info.is_vfr:
        raise MediaError(
            "normalized output is still variable frame rate",
            code=ErrorCode.NORMALIZE_FAILED,
        )
    return info


__all__ = ["normalize_to_cfr"]

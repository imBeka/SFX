"""Media probing via ffprobe.

`parse_probe_json` is a pure function over ffprobe's `-of json` output and is unit-tested
without running ffprobe. `probe()` runs ffprobe through an `FfmpegRunner` and parses the
result. VFR is detected heuristically by comparing the stream's average frame rate against its
base (`r_frame_rate`) — good enough to drive the normalize step and to verify CFR output.

`MediaInfo` is a Phase-1-internal type (not a frozen contract); detection (P2) consumes the
normalized CFR stream, not this struct.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict

from autosfx.errors import ErrorCode, MediaError
from autosfx.media.ffmpeg import FfmpegRunner

_VFR_TOLERANCE = 0.01  # fps difference under this is treated as constant


class MediaInfo(BaseModel):
    """Probed properties of a media file (Phase-1 internal)."""

    model_config = ConfigDict(extra="forbid")

    width: int | None = None
    height: int | None = None
    avg_fps: float | None = None
    r_fps: float | None = None
    is_vfr: bool = False
    duration_ms: int | None = None
    nb_frames: int | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    rotation: int = 0  # degrees CW to rotate for correct display (0/90/180/270)

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None


def _parse_fraction(value: str | None) -> float | None:
    """Parse an ffprobe rate like '30000/1001' into a float; None if unparseable/zero-denom."""

    if not value:
        return None
    try:
        if "/" in value:
            num, denom = value.split("/", 1)
            denom_f = float(denom)
            if denom_f == 0:
                return None
            return float(num) / denom_f
        return float(value)
    except (ValueError, ZeroDivisionError):
        return None


def _to_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_probe_json(data: dict[str, Any]) -> MediaInfo:
    """Build `MediaInfo` from a parsed ffprobe JSON document."""

    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    audio_codec = audio.get("codec_name") if audio else None
    fmt = data.get("format") or {}

    if video is None:
        duration_s = _parse_fraction(fmt.get("duration"))
        return MediaInfo(
            duration_ms=round(duration_s * 1000) if duration_s is not None else None,
            audio_codec=audio_codec,
        )

    avg_fps = _parse_fraction(video.get("avg_frame_rate"))
    r_fps = _parse_fraction(video.get("r_frame_rate"))
    is_vfr = avg_fps is not None and r_fps is not None and abs(avg_fps - r_fps) > _VFR_TOLERANCE

    duration_s = _parse_fraction(video.get("duration")) or _parse_fraction(fmt.get("duration"))

    rotation = 0
    rotate_tag = _to_int(video.get("tags", {}).get("rotate"))
    if rotate_tag is not None:
        rotation = rotate_tag % 360
    else:
        for sd in video.get("side_data_list", []):
            if sd.get("side_data_type") == "Display Matrix":
                try:
                    rotation = int(-float(sd["rotation"])) % 360
                except (KeyError, TypeError, ValueError):
                    pass
                break

    return MediaInfo(
        width=_to_int(video.get("width")),
        height=_to_int(video.get("height")),
        avg_fps=avg_fps,
        r_fps=r_fps,
        is_vfr=is_vfr,
        duration_ms=round(duration_s * 1000) if duration_s is not None else None,
        nb_frames=_to_int(video.get("nb_frames")),
        video_codec=video.get("codec_name"),
        audio_codec=audio_codec,
        rotation=rotation,
    )


async def probe(runner: FfmpegRunner, path: str, *, timeout: float | None = 60.0) -> MediaInfo:
    """Probe `path` with ffprobe and return `MediaInfo`. Raises MediaError on failure."""

    cmd = runner.build_probe_cmd(path)
    rc, out, err = await runner.run(cmd, timeout=timeout)
    if rc != 0:
        raise MediaError(f"ffprobe failed (rc={rc}): {err.strip()}", code=ErrorCode.PROBE_FAILED)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as exc:
        raise MediaError(
            f"ffprobe returned invalid JSON: {exc}", code=ErrorCode.PROBE_FAILED
        ) from exc
    return parse_probe_json(data)


__all__ = ["MediaInfo", "parse_probe_json", "probe"]

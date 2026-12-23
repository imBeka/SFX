"""Ingress validation (type / size / duration).

Pure functions over a transport-agnostic `VideoCandidate` so the rules are unit-tested without
aiogram. Each rejection raises the frozen `ValidationError` with the most specific `ErrorCode`
and a user-facing message; the handler turns that into a friendly reply.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from autosfx.config import Settings
from autosfx.errors import ErrorCode, ValidationError

_VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")


class VideoCandidate(BaseModel):
    """The fields the bot needs from an incoming video/document message."""

    model_config = ConfigDict(extra="forbid")

    file_id: str
    file_unique_id: str | None = None
    file_name: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    duration_s: int | None = None
    width: int | None = None
    height: int | None = None


def _looks_like_video(candidate: VideoCandidate) -> bool:
    if candidate.mime_type and candidate.mime_type.lower().startswith("video/"):
        return True
    return bool(candidate.file_name and candidate.file_name.lower().endswith(_VIDEO_EXTENSIONS))


def validate_video(candidate: VideoCandidate, settings: Settings) -> None:
    """Raise `ValidationError` if `candidate` violates the type/size/duration limits."""

    if not _looks_like_video(candidate):
        raise ValidationError(
            "not a recognized video",
            code=ErrorCode.UNSUPPORTED_MEDIA,
            user_message="Please send a video file (mp4, mov, mkv, webm, …).",
        )

    max_bytes = settings.max_file_size_mb * 1024 * 1024
    if candidate.size_bytes is not None and candidate.size_bytes > max_bytes:
        raise ValidationError(
            "file too large",
            code=ErrorCode.INPUT_TOO_LARGE,
            user_message=f"That video is too large — the limit is {settings.max_file_size_mb} MB.",
        )

    if candidate.duration_s is not None and candidate.duration_s > settings.max_duration_seconds:
        raise ValidationError(
            "video too long",
            code=ErrorCode.INPUT_TOO_LONG,
            user_message=(
                f"That video is too long — the limit is {settings.max_duration_seconds} seconds."
            ),
        )


__all__ = ["VideoCandidate", "validate_video"]

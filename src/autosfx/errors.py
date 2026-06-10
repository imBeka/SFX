"""Error taxonomy for Auto-SFX.

A small, stable set of error codes plus an exception hierarchy. The job/state model
(`autosfx.schemas.job`) records the `ErrorCode` and a user-facing message on failure, so
this taxonomy is part of the frozen Phase 0 contract surface.

Design rules:
- `ErrorCode` values are stable strings (safe to log, store, and branch on). Add new
  members; do not repurpose existing ones.
- Every exception carries a machine `code`, a `user_message` safe to show end users, and a
  `retryable` flag the worker uses to decide retry vs. dead-letter.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Stable, storable error identifiers grouped by subsystem."""

    # ── Validation / input (Phase 1 ingress) ──────────────────────────────────
    INVALID_INPUT = "invalid_input"
    UNSUPPORTED_MEDIA = "unsupported_media"
    INPUT_TOO_LARGE = "input_too_large"
    INPUT_TOO_LONG = "input_too_long"

    # ── Transport (download / upload / bot API) ───────────────────────────────
    DOWNLOAD_FAILED = "download_failed"
    UPLOAD_FAILED = "upload_failed"

    # ── Storage (object store) ────────────────────────────────────────────────
    STORAGE_FAILED = "storage_failed"

    # ── Media processing (probe / normalize / detection) ──────────────────────
    PROBE_FAILED = "probe_failed"
    NORMALIZE_FAILED = "normalize_failed"
    DETECTION_FAILED = "detection_failed"

    # ── Render ────────────────────────────────────────────────────────────────
    RENDER_FAILED = "render_failed"

    # ── Providers (SFX / vision) ──────────────────────────────────────────────
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    PROVIDER_QUOTA = "provider_quota"
    SFX_RESOLUTION_FAILED = "sfx_resolution_failed"

    # ── Generic / internal ────────────────────────────────────────────────────
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class AutoSfxError(Exception):
    """Base class for all Auto-SFX errors.

    Subclasses set class-level defaults; any instance may override them via keyword.
    """

    code: ErrorCode = ErrorCode.INTERNAL
    user_message: str = "Something went wrong while processing your video. Please try again."
    retryable: bool = False

    def __init__(
        self,
        message: str | None = None,
        *,
        code: ErrorCode | None = None,
        user_message: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        self.code = code if code is not None else type(self).code
        self.user_message = user_message if user_message is not None else type(self).user_message
        self.retryable = retryable if retryable is not None else type(self).retryable
        super().__init__(message or self.user_message)


class ValidationError(AutoSfxError):
    """Input failed validation (type/size/duration). Never retryable."""

    code = ErrorCode.INVALID_INPUT
    user_message = "That file can't be processed. Please send a supported video."
    retryable = False


class TransportError(AutoSfxError):
    """Download/upload via the Telegram Bot API failed. Usually retryable."""

    code = ErrorCode.DOWNLOAD_FAILED
    user_message = "Couldn't transfer your file. Please try again in a moment."
    retryable = True


class StorageError(AutoSfxError):
    """Object-store read/write failed. Usually retryable."""

    code = ErrorCode.STORAGE_FAILED
    user_message = "A storage error occurred. Please try again."
    retryable = True


class MediaError(AutoSfxError):
    """Probe/normalize/detection over the media failed."""

    code = ErrorCode.DETECTION_FAILED
    user_message = "We couldn't analyze that video. It may be corrupt or unsupported."
    retryable = False


class RenderError(AutoSfxError):
    """FFmpeg render/mux failed."""

    code = ErrorCode.RENDER_FAILED
    user_message = "We couldn't render the final video. Please try again."
    retryable = False


class ProviderError(AutoSfxError):
    """An SFX or vision provider was unavailable or over quota. Usually retryable."""

    code = ErrorCode.PROVIDER_UNAVAILABLE
    user_message = "A sound/vision service is temporarily unavailable. Please try again."
    retryable = True


__all__ = [
    "AutoSfxError",
    "ErrorCode",
    "MediaError",
    "ProviderError",
    "RenderError",
    "StorageError",
    "TransportError",
    "ValidationError",
]

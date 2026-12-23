"""Ingress validation: accept valid video, reject by type/size/duration with right codes."""

from __future__ import annotations

import pytest

from autosfx.bot.validation import VideoCandidate, validate_video
from autosfx.config import Settings
from autosfx.errors import ErrorCode, ValidationError


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)


def test_accepts_valid_video() -> None:
    candidate = VideoCandidate(file_id="f", mime_type="video/mp4", size_bytes=1000, duration_s=10)
    validate_video(candidate, _settings())  # must not raise


def test_accepts_by_extension_when_mime_missing() -> None:
    candidate = VideoCandidate(file_id="f", file_name="clip.MOV", size_bytes=10)
    validate_video(candidate, _settings())


def test_rejects_non_video() -> None:
    candidate = VideoCandidate(file_id="f", mime_type="image/png", file_name="x.png")
    with pytest.raises(ValidationError) as exc:
        validate_video(candidate, _settings())
    assert exc.value.code is ErrorCode.UNSUPPORTED_MEDIA
    assert exc.value.user_message


def test_rejects_too_large() -> None:
    candidate = VideoCandidate(file_id="f", mime_type="video/mp4", size_bytes=5 * 1024 * 1024)
    with pytest.raises(ValidationError) as exc:
        validate_video(candidate, _settings(max_file_size_mb=1))
    assert exc.value.code is ErrorCode.INPUT_TOO_LARGE


def test_rejects_too_long() -> None:
    candidate = VideoCandidate(file_id="f", mime_type="video/mp4", duration_s=300)
    with pytest.raises(ValidationError) as exc:
        validate_video(candidate, _settings(max_duration_seconds=120))
    assert exc.value.code is ErrorCode.INPUT_TOO_LONG

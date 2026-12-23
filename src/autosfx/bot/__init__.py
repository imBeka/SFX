"""Telegram bot gateway (Phase 1)."""

from __future__ import annotations

from autosfx.bot.handlers import build_router
from autosfx.bot.ingest import IngestResult, IngestService
from autosfx.bot.validation import VideoCandidate, validate_video

__all__ = ["IngestResult", "IngestService", "VideoCandidate", "build_router", "validate_video"]

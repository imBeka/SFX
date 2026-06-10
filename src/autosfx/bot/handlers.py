"""aiogram message handlers.

Deliberately thin: each handler extracts a transport-agnostic `VideoCandidate` and delegates to
`IngestService`, then replies with the ack or the friendly rejection. All real logic lives in the
service so these handlers need no test coverage of their own.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import Document, Message, Video

from autosfx.bot.ingest import IngestService
from autosfx.bot.validation import VideoCandidate

_START_TEXT = "👋 Send me a video (≤2 min, ≤1080p) and I'll add sound effects and send it back."
_OTHER_TEXT = "Please send a video file (mp4, mov, mkv, webm, …)."
_ACK_TEXT = "✅ Got it — your video is queued. I'll post progress here."


def _candidate_from_video(video: Video) -> VideoCandidate:
    return VideoCandidate(
        file_id=video.file_id,
        file_unique_id=video.file_unique_id,
        file_name=video.file_name,
        mime_type=video.mime_type,
        size_bytes=video.file_size,
        duration_s=video.duration,
        width=video.width,
        height=video.height,
    )


def _candidate_from_document(doc: Document) -> VideoCandidate:
    return VideoCandidate(
        file_id=doc.file_id,
        file_unique_id=doc.file_unique_id,
        file_name=doc.file_name,
        mime_type=doc.mime_type,
        size_bytes=doc.file_size,
    )


async def _admit(message: Message, ingest: IngestService, candidate: VideoCandidate) -> None:
    user_id = message.from_user.id if message.from_user else message.chat.id
    result = await ingest.handle_video(
        chat_id=message.chat.id, user_id=user_id, candidate=candidate
    )
    await message.answer(_ACK_TEXT if result.accepted else f"⚠️ {result.reason}")


def build_router(ingest: IngestService) -> Router:
    """Build the message router bound to an `IngestService`."""

    router = Router(name="autosfx")

    @router.message(CommandStart())
    async def on_start(message: Message) -> None:
        await message.answer(_START_TEXT)

    @router.message(F.video)
    async def on_video(message: Message) -> None:
        assert message.video is not None  # guaranteed by the F.video filter
        await _admit(message, ingest, _candidate_from_video(message.video))

    @router.message(F.document)
    async def on_document(message: Message) -> None:
        assert message.document is not None  # guaranteed by the F.document filter
        await _admit(message, ingest, _candidate_from_document(message.document))

    @router.message()
    async def on_other(message: Message) -> None:
        await message.answer(_OTHER_TEXT)

    return router


__all__ = ["build_router"]

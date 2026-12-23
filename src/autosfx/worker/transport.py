"""Telegram transport used by the worker.

A thin Protocol (`Transport`) over the few Bot API calls the worker makes — download bytes,
deliver the result, and send/edit status messages — so the pipeline is testable with a fake.
`AiogramTransport` is the production adapter over an aiogram `Bot`; it also satisfies
`progress.MessageSender`.
"""

from __future__ import annotations

from typing import Any, Protocol

from aiogram import Bot
from aiogram.types import FSInputFile

from autosfx.errors import TransportError


class Transport(Protocol):
    """Telegram operations the worker needs."""

    async def download(self, file_id: str, dest_path: str) -> None: ...

    async def send_video(
        self,
        chat_id: int,
        path: str,
        *,
        caption: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> Any: ...

    async def send_message(self, chat_id: int, text: str) -> Any: ...

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any: ...


class AiogramTransport:
    """`Transport` backed by an aiogram `Bot` (self-hosted Bot API)."""

    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def download(self, file_id: str, dest_path: str) -> None:
        # With a local Bot API server, aiogram reads the file from the server's data dir
        # (shared into this container as a volume). Any failure here is a transport issue.
        try:
            await self._bot.download(file_id, destination=dest_path)
        except Exception as exc:
            raise TransportError(f"download failed: {exc}") from exc

    async def send_video(
        self,
        chat_id: int,
        path: str,
        *,
        caption: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> Any:
        return await self._bot.send_video(
            chat_id, FSInputFile(path), caption=caption, width=width, height=height
        )

    async def send_message(self, chat_id: int, text: str) -> Any:
        return await self._bot.send_message(chat_id, text)

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any:
        return await self._bot.edit_message_text(text, chat_id=chat_id, message_id=message_id)


__all__ = ["AiogramTransport", "Transport"]

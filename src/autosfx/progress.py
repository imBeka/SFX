"""Throttled progress reporting back to a Telegram chat.

The worker emits a status line per pipeline stage; to avoid hammering the Bot API we send one
message and *edit* it in place, throttled to `min_interval` seconds. Important transitions pass
`force=True` to bypass the throttle. `MessageSender` is a minimal Protocol (aiogram's `Bot`
satisfies it) so the reporter is testable with a fake.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from autosfx.logging import get_logger

log = get_logger("progress")


class MessageSender(Protocol):
    """The subset of aiogram's `Bot` the reporter needs."""

    async def send_message(self, chat_id: int, text: str) -> Any: ...

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any: ...


class ProgressReporter:
    """Sends one status message per chat and edits it in place, throttled."""

    def __init__(
        self,
        bot: MessageSender,
        chat_id: int,
        *,
        min_interval: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bot = bot
        self._chat_id = chat_id
        self._min_interval = min_interval
        self._clock = clock
        self._message_id: int | None = None
        self._last = 0.0

    async def update(self, text: str, *, force: bool = False) -> None:
        now = self._clock()
        if self._message_id is None:
            msg = await self._bot.send_message(self._chat_id, text)
            self._message_id = getattr(msg, "message_id", None)
            self._last = now
            return
        if not force and (now - self._last) < self._min_interval:
            return
        try:
            await self._bot.edit_message_text(
                text, chat_id=self._chat_id, message_id=self._message_id
            )
        except Exception as exc:  # editing is best-effort (unchanged text / message too old)
            log.debug("progress_edit_failed", error=str(exc))
        self._last = now


__all__ = ["MessageSender", "ProgressReporter"]

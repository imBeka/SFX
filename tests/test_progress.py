"""Throttled progress reporting: send once, edit thereafter, with throttle + force."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any


class _Bot:
    def __init__(self) -> None:
        self.sends: list[tuple[int, str]] = []
        self.edits: list[tuple[int, int, str]] = []

    async def send_message(self, chat_id: int, text: str) -> Any:
        self.sends.append((chat_id, text))
        return SimpleNamespace(message_id=42)

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any:
        self.edits.append((chat_id, message_id, text))


async def test_first_update_sends_message() -> None:
    from autosfx.progress import ProgressReporter

    bot = _Bot()
    reporter = ProgressReporter(bot, 1, min_interval=1.0, clock=lambda: 0.0)
    await reporter.update("a")
    assert bot.sends == [(1, "a")]
    assert bot.edits == []


async def test_throttle_then_edit() -> None:
    from autosfx.progress import ProgressReporter

    bot = _Bot()
    now = [0.0]
    reporter = ProgressReporter(bot, 1, min_interval=1.0, clock=lambda: now[0])
    await reporter.update("a")  # send
    await reporter.update("b")  # throttled (same instant)
    assert bot.edits == []
    now[0] = 2.0
    await reporter.update("c")  # interval elapsed -> edit
    assert bot.edits == [(1, 42, "c")]


async def test_force_bypasses_throttle() -> None:
    from autosfx.progress import ProgressReporter

    bot = _Bot()
    reporter = ProgressReporter(bot, 1, min_interval=10.0, clock=lambda: 0.0)
    await reporter.update("a")
    await reporter.update("b", force=True)
    assert bot.edits == [(1, 42, "b")]

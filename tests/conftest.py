"""Shared Phase-1 test fixtures: an in-memory async Redis plus injected fakes.

Everything here keeps the unit suite free of Docker, Telegram, and a real Redis. The
`fake_*` doubles satisfy the same Protocols the production wiring uses.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest
from fakeredis import FakeAsyncRedis

from autosfx.config import Settings
from autosfx.errors import StorageError, TransportError
from autosfx.media.probe import MediaInfo
from autosfx.queue.job_store import JobStore
from autosfx.queue.rate_limiter import RateLimiter
from autosfx.queue.redis_queue import JobQueue
from autosfx.schemas.job import MediaRef


class FakeStorage:
    """In-memory `ObjectStore`: records keys and returns a `MediaRef`."""

    def __init__(self) -> None:
        self.objects: dict[str, str | None] = {}
        self.fail_on_put = False

    async def ensure_ready(self) -> None:
        return None

    async def put_file(self, key: str, path: str, *, content_type: str | None = None) -> MediaRef:
        if self.fail_on_put:
            raise StorageError("forced put failure")
        size = os.path.getsize(path) if os.path.exists(path) else 0
        self.objects[key] = content_type
        return MediaRef(storage_key=key, bucket="test", content_type=content_type, size_bytes=size)

    async def get_file(self, key: str, dest_path: str) -> None:
        with open(dest_path, "wb") as fh:
            fh.write(b"DATA")

    async def presigned_get_url(self, key: str, *, expires_seconds: int = 3600) -> str:
        return f"http://example/{key}"


class FakeTransport:
    """Records Telegram interactions; `download` writes a dummy source file."""

    def __init__(self) -> None:
        self.downloads: list[tuple[str, str]] = []
        self.sent_videos: list[tuple[int, str, str | None]] = []
        self.messages: list[tuple[int, str]] = []
        self.edits: list[tuple[int, int, str]] = []
        self.fail_download = False
        self._mid = 0

    async def download(self, file_id: str, dest_path: str) -> None:
        if self.fail_download:
            raise TransportError("forced download failure")
        with open(dest_path, "wb") as fh:
            fh.write(b"FAKEVIDEO")
        self.downloads.append((file_id, dest_path))

    async def send_video(
        self,
        chat_id: int,
        path: str,
        *,
        caption: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> Any:
        self.sent_videos.append((chat_id, path, caption))
        return SimpleNamespace(message_id=-1)

    async def send_message(self, chat_id: int, text: str) -> Any:
        self._mid += 1
        self.messages.append((chat_id, text))
        return SimpleNamespace(message_id=self._mid)

    async def edit_message_text(self, text: str, *, chat_id: int, message_id: int) -> Any:
        self.edits.append((chat_id, message_id, text))
        return True


async def fake_normalize(runner: Any, src: str, dst: str, *, fps: int) -> MediaInfo:
    """Stand-in for `normalize_to_cfr`: writes `dst` and returns plausible CFR info."""

    with open(dst, "wb") as fh:
        fh.write(b"NORMALIZED")
    return MediaInfo(
        width=1280,
        height=720,
        avg_fps=float(fps),
        r_fps=float(fps),
        is_vfr=False,
        duration_ms=3000,
    )


@pytest.fixture
async def redis():
    client = FakeAsyncRedis(decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        retry_backoff_seconds=0.0,
        max_retries=2,
        progress_min_interval_seconds=0.0,
    )


@pytest.fixture
def queue(redis, settings: Settings) -> JobQueue:
    return JobQueue(redis, namespace=settings.queue_namespace)


@pytest.fixture
def job_store(redis, settings: Settings) -> JobStore:
    return JobStore(redis, namespace=settings.queue_namespace)


@pytest.fixture
def rate_limiter(redis, settings: Settings) -> RateLimiter:
    return RateLimiter(
        redis,
        namespace=settings.queue_namespace,
        max_concurrent=settings.user_max_concurrent_jobs,
        per_minute=settings.user_rate_limit_per_minute,
    )


@pytest.fixture
def fake_storage() -> FakeStorage:
    return FakeStorage()


@pytest.fixture
def fake_transport() -> FakeTransport:
    return FakeTransport()


@pytest.fixture
def normalize_fn():
    return fake_normalize

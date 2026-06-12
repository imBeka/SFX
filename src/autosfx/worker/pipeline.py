"""The per-job processing pipeline (P1: full loop minus detection/render).

Walks a job through the frozen `JobStatus` lifecycle:
`DOWNLOADING → NORMALIZING → DETECTING → RENDERING → DELIVERING → DONE`, persisting state and
emitting throttled progress at each step. Detection/render are P1 stubs (a brief pause); the
delivered placeholder is the **normalized CFR video**, which proves the transport + probe +
normalize path actually ran. The original is retained in object storage for P3's final mux.

`run()` raises `AutoSfxError` on failure; the `Worker` owns the retry/dead-letter decision.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable

from autosfx.config import Settings
from autosfx.errors import ErrorCode, MediaError
from autosfx.logging import get_logger
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.normalize import normalize_to_cfr
from autosfx.media.probe import MediaInfo
from autosfx.progress import ProgressReporter
from autosfx.queue.job_store import JobStore
from autosfx.schemas.job import Job, JobStatus
from autosfx.storage.object_store import ObjectStore
from autosfx.worker.transport import Transport

# Signature of the CFR normalize step; injectable so the pipeline is testable without ffmpeg.
NormalizeFn = Callable[..., Awaitable[MediaInfo]]

log = get_logger("pipeline")

_PLACEHOLDER_CAPTION = "✅ Phase 1 placeholder — normalized CFR video (no sound effects yet)."


class _NullProgress:
    """No-op progress sink for jobs without a chat (defensive; ingest always sets one)."""

    async def update(self, text: str, *, force: bool = False) -> None:
        return None


def _source_ext(file_name: str | None) -> str:
    ext = os.path.splitext(file_name or "")[1].lower()
    return ext if ext else ".mp4"


class Pipeline:
    """Runs one job end-to-end. Injected deps keep it testable without Docker/Telegram."""

    def __init__(
        self,
        *,
        storage: ObjectStore,
        job_store: JobStore,
        runner: FfmpegRunner,
        transport: Transport,
        settings: Settings,
        stub_delay: float = 0.5,
        normalize_fn: NormalizeFn = normalize_to_cfr,
    ) -> None:
        self._storage = storage
        self._job_store = job_store
        self._runner = runner
        self._transport = transport
        self._settings = settings
        self._stub_delay = stub_delay
        self._normalize_fn = normalize_fn

    async def run(self, job_id: str) -> Job:
        job = await self._job_store.load(job_id)
        if job is None:
            raise MediaError(f"job {job_id} not found", code=ErrorCode.INTERNAL)
        meta = await self._job_store.load_meta(job_id)
        if meta is None:
            raise MediaError(f"job {job_id} has no ingest metadata", code=ErrorCode.INTERNAL)

        reporter = (
            ProgressReporter(
                self._transport,
                job.chat_id,
                min_interval=self._settings.progress_min_interval_seconds,
            )
            if job.chat_id is not None
            else _NullProgress()
        )

        work_dir = tempfile.mkdtemp(prefix=f"autosfx-{job_id}-")
        try:
            # ── DOWNLOADING ───────────────────────────────────────────────────
            await self._set_status(job, JobStatus.DOWNLOADING)
            await reporter.update("⬇️ Downloading your video…")
            src_path = os.path.join(work_dir, f"source{_source_ext(meta.file_name)}")
            await self._transport.download(meta.file_id, src_path)
            source_key = f"sources/{job_id}/source{_source_ext(meta.file_name)}"
            job.source_input = await self._storage.put_file(
                source_key, src_path, content_type=meta.mime_type or "video/mp4"
            )
            await self._job_store.save(job)

            # ── NORMALIZING (→ CFR) ───────────────────────────────────────────
            await self._set_status(job, JobStatus.NORMALIZING)
            await reporter.update("🎞️ Normalizing to constant frame rate…")
            norm_path = os.path.join(work_dir, "normalized.mp4")
            info = await self._normalize_fn(
                self._runner, src_path, norm_path, fps=self._settings.normalize_target_fps
            )
            norm_key = f"normalized/{job_id}/normalized.mp4"
            job.normalized_input = await self._storage.put_file(
                norm_key, norm_path, content_type="video/mp4"
            )
            if info.duration_ms is not None:
                job.normalized_input.duration_ms = info.duration_ms
            await self._job_store.save(job)
            log.info(
                "normalized",
                job_id=job_id,
                fps=info.avg_fps,
                width=info.width,
                height=info.height,
            )

            # ── DETECTING / RENDERING (P1 stubs) ──────────────────────────────
            await self._set_status(job, JobStatus.DETECTING)
            await reporter.update("🔎 Detecting on-screen events… (coming in Phase 2)")
            await asyncio.sleep(self._stub_delay)
            await self._set_status(job, JobStatus.RENDERING)
            await reporter.update("🎚️ Mixing sound effects… (coming in Phase 3)")
            await asyncio.sleep(self._stub_delay)

            # ── DELIVERING (placeholder = normalized CFR video) ───────────────
            await self._set_status(job, JobStatus.DELIVERING)
            await reporter.update("📤 Sending your result…", force=True)
            if job.chat_id is not None:
                await self._transport.send_video(
                    job.chat_id,
                    norm_path,
                    caption=_PLACEHOLDER_CAPTION,
                    width=info.width,
                    height=info.height,
                )

            # ── DONE ──────────────────────────────────────────────────────────
            await self._set_status(job, JobStatus.DONE)
            await reporter.update("✅ Done!", force=True)
            return job
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _set_status(self, job: Job, status: JobStatus) -> None:
        job.status = status
        await self._job_store.save(job)


__all__ = ["Pipeline"]

"""The per-job processing pipeline (P4: full detect → render → deliver loop).

Walks a job through the frozen `JobStatus` lifecycle:
`DOWNLOADING → NORMALIZING → DETECTING → RENDERING → DELIVERING → DONE`, persisting state and
emitting throttled progress at each step. DETECTING runs the classical-CV pass plus diegetic
Foley (`detect_stage`); RENDERING resolves cues and produces the three outputs (`render_stage`).
The combined sound-effected video is delivered to chat and all three outputs + provenance are
persisted on the `Job`.

`run()` raises `AutoSfxError` on failure; the `Worker` owns the retry/dead-letter decision.
"""

from __future__ import annotations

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
from autosfx.render import RenderResult
from autosfx.schemas.job import Job, JobStatus, OutputKind, OutputRef
from autosfx.schemas.license import AssetProvenance, LicenseInfo
from autosfx.storage.object_store import ObjectStore
from autosfx.worker.stages import DetectFn, RenderFn, detect_stage, render_stage
from autosfx.worker.transport import Transport

# Signature of the CFR normalize step; injectable so the pipeline is testable without ffmpeg.
NormalizeFn = Callable[..., Awaitable[MediaInfo]]

log = get_logger("pipeline")

# Maps each render output to its stored object name + content type.
_OUTPUT_SPECS: tuple[tuple[OutputKind, str, str], ...] = (
    (OutputKind.COMBINED, "combined.mp4", "video/mp4"),
    (OutputKind.FULL_MIX_AUDIO, "full_mix.m4a", "audio/mp4"),
    (OutputKind.SFX_STEM, "sfx_stem.m4a", "audio/mp4"),
)


def _unique_licenses(provenance: list[AssetProvenance]) -> list[LicenseInfo]:
    """Deduplicate the per-asset licenses behind the used cues, preserving first-seen order."""

    licenses: list[LicenseInfo] = []
    for entry in provenance:
        if entry.license not in licenses:
            licenses.append(entry.license)
    return licenses


def _done_caption(cue_count: int) -> str:
    """Delivery caption summarizing how many sound effects were placed."""

    if cue_count == 0:
        return "✅ Done — no sound effects matched this clip."
    suffix = "" if cue_count == 1 else "s"
    return f"✅ Done — added {cue_count} sound effect{suffix}."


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
        detect_fn: DetectFn = detect_stage,
        render_fn: RenderFn = render_stage,
    ) -> None:
        self._storage = storage
        self._job_store = job_store
        self._runner = runner
        self._transport = transport
        self._settings = settings
        self._stub_delay = stub_delay
        self._normalize_fn = normalize_fn
        self._detect_fn = detect_fn
        self._render_fn = render_fn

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

            # ── DETECTING (classical CV + diegetic Foley) ─────────────────────
            await self._set_status(job, JobStatus.DETECTING)
            await reporter.update("🔎 Detecting on-screen events…")
            events = await self._detect_fn(
                norm_path,
                settings=self._settings,
                fps=float(self._settings.normalize_target_fps),
            )
            log.info("detected", job_id=job_id, events=len(events))

            # ── RENDERING (resolve cues → one filtergraph → three outputs) ────
            await self._set_status(job, JobStatus.RENDERING)
            await reporter.update("🎚️ Mixing sound effects…")
            render_result = await self._render_fn(
                norm_path,
                events=events,
                settings=self._settings,
                runner=self._runner,
                out_dir=os.path.join(work_dir, "render"),
                video_info=info,
                profile=job.profile,
            )
            job.provenance = render_result.provenance
            await self._store_outputs(job, render_result)
            await self._job_store.save(job)
            log.info(
                "rendered",
                job_id=job_id,
                cues=len(render_result.cues),
                skipped=len(render_result.skipped_event_indices),
            )

            # ── DELIVERING (combined sound-effected video) ────────────────────
            await self._set_status(job, JobStatus.DELIVERING)
            await reporter.update("📤 Sending your result…", force=True)
            if job.chat_id is not None:
                await self._transport.send_video(
                    job.chat_id,
                    render_result.combined_path,
                    caption=_done_caption(len(render_result.cues)),
                )

            # ── DONE ──────────────────────────────────────────────────────────
            await self._set_status(job, JobStatus.DONE)
            await reporter.update("✅ Done!", force=True)
            return job
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    async def _store_outputs(self, job: Job, render_result: RenderResult) -> None:
        """Persist each render output to the object store and record it on the job (C5)."""

        licenses = _unique_licenses(job.provenance)
        paths = {
            OutputKind.COMBINED: render_result.combined_path,
            OutputKind.FULL_MIX_AUDIO: render_result.full_mix_path,
            OutputKind.SFX_STEM: render_result.sfx_stem_path,
        }
        outputs: list[OutputRef] = []
        for kind, name, content_type in _OUTPUT_SPECS:
            ref = await self._storage.put_file(
                f"outputs/{job.job_id}/{name}", paths[kind], content_type=content_type
            )
            outputs.append(OutputRef(kind=kind, media=ref, licenses=licenses))
        job.outputs = outputs

    async def _set_status(self, job: Job, status: JobStatus) -> None:
        job.status = status
        await self._job_store.save(job)


__all__ = ["Pipeline"]

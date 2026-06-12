"""Render orchestrator (P3): resolve → timeline → filtergraph → ffmpeg → verify.

`render()` is the single entry point P4 wires into the worker's RENDERING stage. It takes
detected events plus a mapping profile and an `SFXProvider`, fills each event's
`sfx_resolution` (the schema's designated fill-in point), and produces the three output
files in one ffmpeg invocation. Events the provider cannot resolve are skipped — a missing
sound must not fail the whole job.
"""

from __future__ import annotations

import os

from pydantic import BaseModel, ConfigDict

from autosfx.errors import ProviderError, RenderError
from autosfx.interfaces.sfx_provider import SFXProvider, SfxResolutionResult
from autosfx.logging import get_logger
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import MediaInfo, probe
from autosfx.render.filtergraph import build_render_plan
from autosfx.render.timeline import PlacedCue, build_timeline, merge_cues
from autosfx.schemas.event import Event, SfxResolution
from autosfx.schemas.license import AssetProvenance
from autosfx.schemas.mapping import MappingProfile

logger = get_logger(__name__)


class RenderResult(BaseModel):
    """Everything the render stage produced for one job."""

    model_config = ConfigDict(extra="forbid")

    combined_path: str
    full_mix_path: str
    sfx_stem_path: str
    provenance: list[AssetProvenance]
    cues: list[PlacedCue]
    skipped_event_indices: list[int]


async def render(
    *,
    video_path: str,
    events: list[Event],
    profile: MappingProfile,
    provider: SFXProvider,
    runner: FfmpegRunner,
    out_dir: str,
    video_info: MediaInfo | None = None,
    timeout: float = 600.0,
) -> RenderResult:
    """Render `events` onto `video_path`, producing combined / full-mix / SFX-stem files."""

    if video_info is None:
        video_info = await probe(runner, video_path)
    if video_info.duration_ms is None:
        raise RenderError(f"cannot render {video_path!r}: unknown duration")

    resolutions: list[SfxResolutionResult | None] = []
    skipped: list[int] = []
    for index, event in enumerate(events):
        try:
            result = await provider.resolve(event, profile)
        except ProviderError as exc:
            logger.warning(
                "sfx_resolution_skipped",
                event_index=index,
                event_type=event.event_type.value,
                error=str(exc),
            )
            resolutions.append(None)
            skipped.append(index)
            continue
        audio = result.audio_ref
        event.sfx_resolution = SfxResolution(
            sound_id=result.sound_id,
            category=result.category,
            provider=result.license.source,
            license=result.license,
            target_duration_ms=audio.target_duration_ms,
            loop=audio.loop,
            duck=audio.duck,
            gain_db=audio.gain_db,
            fade_in_ms=audio.fade_in_ms,
            fade_out_ms=audio.fade_out_ms,
        )
        resolutions.append(result)

    cues = merge_cues(build_timeline(events, resolutions, video_duration_ms=video_info.duration_ms))

    os.makedirs(out_dir, exist_ok=True)  # docker mode mounts the dir; it must exist first
    plan = build_render_plan(
        cues,
        video_path=video_path,
        out_dir=out_dir,
        has_audio=video_info.has_audio,
        video_duration_ms=video_info.duration_ms,
        mix=profile.mix,
    )
    cmd = runner.build_render_cmd(plan.args, paths=plan.mount_paths)
    rc, _, err = await runner.run(cmd, timeout=timeout)
    if rc != 0:
        raise RenderError(f"ffmpeg render failed (rc={rc}): {err.strip()[-2000:]}")
    for path in plan.output_paths:
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            raise RenderError(f"render produced no output at {path!r}")

    provenance = [
        AssetProvenance(
            asset_ref=result.audio_ref.ref,
            provider=result.license.source,
            license=result.license,
            event_index=index,
        )
        for index, result in enumerate(resolutions)
        if result is not None
    ]
    logger.info(
        "render_complete",
        cues=len(cues),
        events=len(events),
        skipped=len(skipped),
        mix_mode=profile.mix.mix_mode,
    )
    return RenderResult(
        combined_path=plan.combined_path,
        full_mix_path=plan.full_mix_path,
        sfx_stem_path=plan.sfx_stem_path,
        provenance=provenance,
        cues=cues,
        skipped_event_indices=skipped,
    )


__all__ = ["RenderResult", "render"]

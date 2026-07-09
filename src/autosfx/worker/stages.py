"""Production detection + render stages wired into the worker pipeline (P4).

`Pipeline` injects these two async callables the same way it injects `normalize_fn`, so the
state machine stays unit-testable without ffmpeg/opencv/network/API keys. Each stage owns the
construction of its heavyweight collaborators (detection engine, vision/SFX providers) from
`Settings`:

- `detect_stage` runs P2's classical-CV pass and, when a Gemini key is configured, the PF
  diegetic-Foley pass over the shared shot/motion artifacts. A Gemini/ElevenLabs outage
  degrades to CV-only events rather than failing the job.
- `render_stage` resolves cues through a `RoutingSfxProvider` (local pack + optional ElevenLabs
  generator) and produces the three output files via P3's `render()`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from autosfx.config import Settings
from autosfx.detect import detect_events_async
from autosfx.errors import ProviderError
from autosfx.foley import detect_foley_events
from autosfx.logging import get_logger
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import MediaInfo
from autosfx.providers import ElevenLabsProvider, GeminiProvider
from autosfx.render import RenderResult, render
from autosfx.schemas.event import Event
from autosfx.sfx.default_mapping import default_mapping_config
from autosfx.sfx.local_provider import LocalProvider
from autosfx.sfx.routing import RoutingSfxProvider

logger = get_logger("stages")

# Injectable seams (production defaults below); keeps Pipeline testable without heavy deps.
DetectFn = Callable[..., Awaitable[list[Event]]]
RenderFn = Callable[..., Awaitable[RenderResult]]


async def detect_stage(video_path: str, *, settings: Settings, fps: float) -> list[Event]:
    """Run the classical-CV pass and, when keyed, the diegetic-Foley pass; merge the events."""

    result = await detect_events_async(video_path)
    events = list(result.events)
    if settings.gemini_api_key:
        try:
            provider = GeminiProvider(settings.gemini_api_key, model=settings.gemini_model)
            foley = await detect_foley_events(
                video_path,
                shots=result.shots,
                motion=result.motion,
                provider=provider,
                fps=fps,
            )
            events += foley
        except ProviderError as exc:
            # A captioner outage must never fail the job — ship the CV-only events.
            logger.warning("foley_skipped", error=str(exc))
    return events


async def render_stage(
    video_path: str,
    *,
    events: list[Event],
    settings: Settings,
    runner: FfmpegRunner,
    out_dir: str,
    video_info: MediaInfo | None,
    profile: str | None,
) -> RenderResult:
    """Resolve cues (local pack + optional ElevenLabs generator) and render the three outputs."""

    library = LocalProvider(settings.sfx_pack_dir)
    generator = (
        ElevenLabsProvider(settings.elevenlabs_api_key, cache_dir=settings.sfx_gen_cache_dir)
        if settings.elevenlabs_api_key
        else None
    )
    sfx = RoutingSfxProvider(library=library, generator=generator)
    mapping_profile = default_mapping_config().get_profile(profile)
    try:
        return await render(
            video_path=video_path,
            events=events,
            profile=mapping_profile,
            provider=sfx,
            runner=runner,
            out_dir=out_dir,
            video_info=video_info,
        )
    finally:
        if generator is not None:
            await generator.aclose()


__all__ = ["DetectFn", "RenderFn", "detect_stage", "render_stage"]

"""RoutingSfxProvider — compose a generator + a library provider (PF).

The render engine takes a single `SFXProvider`. This composite routes `GENERATE` rules to a
generator (ElevenLabs) and everything else to the library (local pack). If generation fails
for any reason, the cue falls back to the library bed rather than being dropped — a job
degrades gracefully instead of losing sounds. With `generator=None` it is pure library
behavior, so it is safe as the universal default the worker constructs in P4.
"""

from __future__ import annotations

from autosfx.errors import ProviderError
from autosfx.interfaces.sfx_provider import SFXProvider, SfxResolutionResult
from autosfx.logging import get_logger
from autosfx.schemas.event import Event
from autosfx.schemas.mapping import MappingProfile, ResolutionMode
from autosfx.sfx.resolution import find_rule

logger = get_logger(__name__)


class RoutingSfxProvider(SFXProvider):
    """Route GENERATE rules to `generator`; everything else (and all failures) to `library`."""

    name = "routing"

    def __init__(self, *, library: SFXProvider, generator: SFXProvider | None = None) -> None:
        self._library = library
        self._generator = generator

    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        rule = find_rule(event, profile)
        if (
            self._generator is not None
            and rule is not None
            and rule.resolution_mode is ResolutionMode.GENERATE
        ):
            try:
                return await self._generator.resolve(event, profile)
            except ProviderError as exc:
                logger.warning(
                    "sfx_generation_fallback",
                    taxonomy_tag=event.taxonomy_tag,
                    generator=self._generator.name,
                    error=str(exc),
                )
        return await self._library.resolve(event, profile)


__all__ = ["RoutingSfxProvider"]

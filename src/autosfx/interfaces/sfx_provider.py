"""SFX provider interface (roadmap §P0, correction C5).

The seam that lets the SFX *source* be swapped without touching detection or render:
local pack (P3) → ElevenLabs (P6) → Epidemic / Freesound (P8). Every provider resolves an
event to a concrete `AudioRef` **and** a `LicenseInfo`, so provenance is captured at the
moment a sound is chosen — never retrofitted.

`resolve` is async because real providers (ElevenLabs/Freesound/Epidemic) make network calls;
the bundled-pack provider just returns immediately.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, ConfigDict, Field

from autosfx.schemas.event import Event
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingProfile


class AudioRef(BaseModel):
    """A reference to a resolved/generated audio asset (not the bytes)."""

    model_config = ConfigDict(extra="forbid")

    ref: str  # local path, object-store key, or provider sound id
    duration_ms: int | None = Field(default=None, ge=0)
    sample_rate: int | None = Field(default=None, gt=0)
    content_type: str | None = None
    # Sustained-cue render hints (interval/diegetic events); defaults reproduce one-shot behavior.
    target_duration_ms: int | None = Field(
        default=None, ge=0, description="Place/loop/pad to this duration; None = one-shot"
    )
    loop: bool = False
    duck: bool = False
    gain_db: float | None = None
    fade_in_ms: int | None = Field(default=None, ge=0)
    fade_out_ms: int | None = Field(default=None, ge=0)


class SfxResolutionResult(BaseModel):
    """What a provider returns for one event: the audio plus its license."""

    model_config = ConfigDict(extra="forbid")

    audio_ref: AudioRef
    license: LicenseInfo
    sound_id: str
    category: str | None = None


class SFXProvider(ABC):
    """Resolve an event (under an active mapping profile) to a sound + license."""

    name: str = "abstract"

    @abstractmethod
    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        """Return the sound + license for `event` using `profile`'s rules."""
        raise NotImplementedError


class StubLocalProvider(SFXProvider):
    """Phase 0 placeholder. Resolves via the profile but returns a synthetic ref.

    Validates the end-to-end contract shape (event + profile in → audio_ref + license out)
    without shipping any real audio. The curated pack + real LocalProvider land in P3.
    """

    name = "stub_local"

    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        rule = profile.resolve(event.event_type, event.modifiers)
        category = rule.sfx_category if rule else event.event_type.value
        sound_id = rule.sound_id if (rule and rule.sound_id) else f"{category}.default"
        return SfxResolutionResult(
            audio_ref=AudioRef(ref=f"local://{sound_id}", content_type="audio/wav"),
            license=LicenseInfo(
                source=LicenseSource.LOCAL_PACK,
                terms="royalty-free (bundled pack)",
            ),
            sound_id=sound_id,
            category=category,
        )


__all__ = ["AudioRef", "SFXProvider", "SfxResolutionResult", "StubLocalProvider"]

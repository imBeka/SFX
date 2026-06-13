"""LocalProvider — the real bundled-pack SFXProvider (P3).

Resolves an event through the active mapping profile to a wav in the local sound pack and
returns its absolute path plus the per-sound license from the manifest. GENERATE-mode rules
fall back to the same library lookup (a local pack cannot generate); PF's ElevenLabs provider
later serves those rules for real with no engine change.
"""

from __future__ import annotations

from pathlib import Path

from autosfx.errors import ErrorCode, ProviderError
from autosfx.interfaces.sfx_provider import AudioRef, SFXProvider, SfxResolutionResult
from autosfx.schemas.event import Event
from autosfx.schemas.mapping import MappingProfile, MappingRule
from autosfx.sfx.pack import BUNDLED_PACK_DIR, PackManifest, SoundEntry, load_pack
from autosfx.sfx.resolution import DEFAULT_FADE_IN_MS, DEFAULT_FADE_OUT_MS, cue_hints, find_rule

_GENERATE_FALLBACK_CATEGORY = "foley_generic"


class LocalProvider(SFXProvider):
    """SFXProvider over a local pack directory (manifest + wavs)."""

    name = "local_pack"

    def __init__(
        self, pack_dir: str | Path | None = None, manifest: PackManifest | None = None
    ) -> None:
        self._pack_dir = Path(pack_dir) if pack_dir is not None else BUNDLED_PACK_DIR
        self._manifest = manifest or load_pack(self._pack_dir)
        self._by_id: dict[str, SoundEntry] = {s.sound_id: s for s in self._manifest.sounds}
        self._by_category: dict[str, list[SoundEntry]] = {}
        for entry in sorted(self._manifest.sounds, key=lambda s: s.sound_id):
            self._by_category.setdefault(entry.category, []).append(entry)

    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        rule = find_rule(event, profile)
        if rule is None:
            raise ProviderError(
                f"no mapping rule for event_type={event.event_type.value!r} "
                f"taxonomy_tag={event.taxonomy_tag!r} in profile {profile.name!r}",
                code=ErrorCode.SFX_RESOLUTION_FAILED,
                retryable=False,
            )
        entry = self._find_sound(rule)
        if entry is None:
            raise ProviderError(
                f"pack {self._manifest.name!r} has no sound for rule "
                f"(sound_id={rule.sound_id!r}, category={rule.sfx_category!r})",
                code=ErrorCode.SFX_RESOLUTION_FAILED,
                retryable=False,
            )
        return SfxResolutionResult(
            audio_ref=self._build_audio_ref(event, entry),
            license=entry.license,
            sound_id=entry.sound_id,
            category=entry.category,
        )

    def _find_sound(self, rule: MappingRule) -> SoundEntry | None:
        if rule.sound_id is not None:
            entry = self._by_id.get(rule.sound_id)
            if entry is not None:
                return entry
        candidates = self._by_category.get(rule.sfx_category)
        if candidates:
            return candidates[0]
        # GENERATE rules with no library equivalent fall back to the generic Foley bed.
        fallback = self._by_category.get(_GENERATE_FALLBACK_CATEGORY)
        return fallback[0] if fallback else None

    def _build_audio_ref(self, event: Event, entry: SoundEntry) -> AudioRef:
        target_duration_ms, duck = cue_hints(event)
        loop = False
        fade_in_ms: int | None = None
        fade_out_ms: int | None = None
        if event.end_pts_ms is not None:
            loop = entry.loopable
            fade_in_ms = DEFAULT_FADE_IN_MS
            fade_out_ms = DEFAULT_FADE_OUT_MS
        return AudioRef(
            ref=str((self._pack_dir / entry.file).resolve()),
            duration_ms=entry.duration_ms,
            sample_rate=entry.sample_rate,
            content_type="audio/wav",
            target_duration_ms=target_duration_ms,
            loop=loop,
            duck=duck,
            gain_db=entry.default_gain_db,
            fade_in_ms=fade_in_ms,
            fade_out_ms=fade_out_ms,
        )


__all__ = ["LocalProvider"]

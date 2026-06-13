"""The default MappingConfig shipped with P3.

Two profiles over one shared rule list: `accents` (default — subtle SFX over the original
audio) and `full` (foregrounded mix). The rules cover every current EventType plus a small
set of AudioSet-style Foley tags routed to GENERATE — LocalProvider falls back to the
library for those until PF's ElevenLabs provider serves them for real.
"""

from __future__ import annotations

from autosfx.foley.taxonomy import CANONICAL_TAGS
from autosfx.schemas.event import EventType, Modifier
from autosfx.schemas.mapping import (
    MappingConfig,
    MappingProfile,
    MappingRule,
    MixSettings,
    ResolutionMode,
)

# AudioSet-style diegetic classes routed to generation (PF). Single source of truth: the
# canonical taxonomy. PF's ElevenLabs provider serves these; LocalProvider falls back to the
# generic Foley bed when no key is configured.
_FOLEY_TAGS = sorted(CANONICAL_TAGS)


def _rules() -> list[MappingRule]:
    rules = [
        MappingRule(event_type=EventType.CLICK, sfx_category="click", sound_id="click.default"),
        MappingRule(
            event_type=EventType.CLICK,
            modifiers=[Modifier.BUTTON],
            sfx_category="click",
            sound_id="click.button",
        ),
        MappingRule(event_type=EventType.TYPING, sfx_category="typing", sound_id="typing.tick"),
        MappingRule(
            event_type=EventType.TYPING,
            modifiers=[Modifier.PER_CHAR],
            sfx_category="typing",
            sound_id="typing.loop",
        ),
        MappingRule(
            event_type=EventType.TYPING,
            modifiers=[Modifier.PASTE],
            sfx_category="text_pop",
            sound_id="text.pop",
        ),
        MappingRule(event_type=EventType.TEXT_APPEARS, sfx_category="text_pop"),
        MappingRule(
            event_type=EventType.TEXT_APPEARS,
            modifiers=[Modifier.HEADING],
            sfx_category="ui_pop",
        ),
        MappingRule(event_type=EventType.SCENE_TRANSITION, sfx_category="whoosh"),
        MappingRule(
            event_type=EventType.SCENE_TRANSITION,
            modifiers=[Modifier.CUT],
            sfx_category="whoosh",
            sound_id="transition.whoosh",
        ),
        MappingRule(
            event_type=EventType.SCENE_TRANSITION,
            modifiers=[Modifier.FADE],
            sfx_category="swell",
            sound_id="transition.swell",
        ),
        MappingRule(event_type=EventType.MODAL_OPEN, sfx_category="ui_pop"),
        MappingRule(event_type=EventType.NOTIFICATION, sfx_category="ui_pop"),
        MappingRule(event_type=EventType.HOVER, sfx_category="ui_pop"),
        # Generic diegetic default (FOLEY events whose tag has no specific rule).
        MappingRule(event_type=EventType.FOLEY, sfx_category="foley_generic"),
    ]
    rules += [
        MappingRule(
            event_type=EventType.FOLEY,
            taxonomy_tag=tag,
            sfx_category="foley_generic",
            resolution_mode=ResolutionMode.GENERATE,
        )
        for tag in _FOLEY_TAGS
    ]
    return rules


def default_mapping_config() -> MappingConfig:
    """Build the default mapping config: `accents` (default) and `full` profiles."""

    return MappingConfig(
        default_profile="accents",
        profiles=[
            MappingProfile(
                name="accents",
                description="Subtle SFX accents over the original audio (default)",
                rules=_rules(),
                mix=MixSettings(mix_mode="accents", duck=True, duck_db=-12.0, sidechain=False),
            ),
            MappingProfile(
                name="full",
                description="Foregrounded SFX mix",
                rules=_rules(),
                mix=MixSettings(mix_mode="full", duck=True, duck_db=-12.0, sidechain=False),
            ),
        ],
    )


__all__ = ["default_mapping_config"]

"""Shared event→rule resolution + sustained-cue hint policy (P3/PF).

Extracted from `LocalProvider` so every `SFXProvider` (local pack, ElevenLabs generator) and
the `RoutingSfxProvider` agree on which rule an event matches and what placement hints a cue
carries — without duplicating the logic three times.
"""

from __future__ import annotations

from autosfx.schemas.event import Event, EventFamily
from autosfx.schemas.mapping import MappingProfile, MappingRule

# Sustained-cue defaults applied when building an AudioRef for interval events.
DEFAULT_FADE_IN_MS = 30
DEFAULT_FADE_OUT_MS = 120
SUSTAINED_THRESHOLD_MS = 500  # cues at least this long duck the original audio


def find_rule(event: Event, profile: MappingProfile) -> MappingRule | None:
    """Resolve `event` to a mapping rule: tag-match for diegetic cues, else type+modifiers."""

    if event.event_family is EventFamily.DIEGETIC and event.taxonomy_tag:
        rule = profile.resolve_tag(event.taxonomy_tag)
        if rule is not None:
            return rule
    return profile.resolve(event.event_type, event.modifiers)


def cue_hints(event: Event) -> tuple[int | None, bool]:
    """Return `(target_duration_ms, duck)` from the event's interval and family.

    Interval events render to their measured duration; a cue ducks the bed when it is
    sustained (>= 500 ms) or diegetic. Point symbolic events get `(None, False)`.
    """

    target_duration_ms = event.end_pts_ms - event.pts_ms if event.end_pts_ms is not None else None
    sustained = target_duration_ms is not None and target_duration_ms >= SUSTAINED_THRESHOLD_MS
    duck = sustained or event.event_family is EventFamily.DIEGETIC
    return target_duration_ms, duck


__all__ = [
    "DEFAULT_FADE_IN_MS",
    "DEFAULT_FADE_OUT_MS",
    "SUSTAINED_THRESHOLD_MS",
    "cue_hints",
    "find_rule",
]

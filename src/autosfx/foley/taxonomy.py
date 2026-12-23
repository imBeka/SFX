"""AudioSet-style Foley taxonomy (PF).

A small, curated set of diegetic sound classes plus an alias map that normalizes the
free-form tags a captioner emits ("Pouring Liquid", "typing on keyboard") into canonical
snake_case ids. The canonical set is the single source of truth for the GENERATE mapping
rules in `sfx/default_mapping.py` and supplies a default generation prompt per tag for the
ElevenLabs provider when a caption carries no description.

Unknown tags are *not* dropped: `normalize_tag` returns the structurally-normalized form so
the catch-all `FOLEY → foley_generic (LIBRARY)` rule still maps them to a generic bed.
"""

from __future__ import annotations

import re

# Canonical tag → default Text-to-SFX prompt (used when a caption has no description).
TAG_PROMPTS: dict[str, str] = {
    "water_pour": "Liquid pouring into a glass, clean and clear, isolated, no music",
    "liquid_splash": "A short water splash, droplets, clean and isolated",
    "fizz": "Carbonated drink fizzing and bubbling, soft and close, isolated",
    "footsteps": "Footsteps walking on a hard floor, steady pace, isolated",
    "impact": "A solid object impact thud, dry and punchy, isolated, no reverb",
    "door_close": "A door closing with a soft latch click, isolated",
    "door_open": "A door opening with a light creak, isolated",
    "keyboard": "Fast laptop keyboard typing, mechanical key presses, isolated",
    "glass_clink": "Two glasses clinking together in a toast, bright, isolated",
    "paper_rustle": "Paper pages rustling and turning, crisp, isolated",
    "cloth_movement": "Soft cloth and fabric movement, gentle rustle, isolated",
    "object_place": "An object being set down on a wooden surface, soft tap, isolated",
    "whoosh_motion": "A quick airy whoosh of fast motion passing by, clean",
    "click_mechanical": "A single mechanical switch click, crisp and dry, isolated",
    "applause": "A small group applauding, warm clapping, isolated",
    "spray": "An aerosol spray hiss, short burst, isolated",
}

CANONICAL_TAGS: frozenset[str] = frozenset(TAG_PROMPTS)

# Free-form caption phrasings → canonical tag. Keys are already structurally normalized
# (lowercase, non-alphanumeric runs collapsed to "_"), so lookup happens after `_structural`.
_ALIASES: dict[str, str] = {
    "pouring_liquid": "water_pour",
    "pour": "water_pour",
    "pouring": "water_pour",
    "water_pouring": "water_pour",
    "pouring_water": "water_pour",
    "liquid_pour": "water_pour",
    "splash": "liquid_splash",
    "water_splash": "liquid_splash",
    "fizzing": "fizz",
    "carbonation": "fizz",
    "bubbles": "fizz",
    "typing": "keyboard",
    "typing_on_keyboard": "keyboard",
    "keyboard_typing": "keyboard",
    "keypress": "keyboard",
    "keystrokes": "keyboard",
    "walking": "footsteps",
    "footstep": "footsteps",
    "steps": "footsteps",
    "running": "footsteps",
    "thud": "impact",
    "hit": "impact",
    "bang": "impact",
    "knock": "impact",
    "slam": "door_close",
    "door_shut": "door_close",
    "door_slam": "door_close",
    "clink": "glass_clink",
    "glass_clinking": "glass_clink",
    "toast": "glass_clink",
    "paper": "paper_rustle",
    "page_turn": "paper_rustle",
    "rustle": "paper_rustle",
    "cloth": "cloth_movement",
    "fabric": "cloth_movement",
    "clothing": "cloth_movement",
    "place_object": "object_place",
    "set_down": "object_place",
    "tap": "object_place",
    "whoosh": "whoosh_motion",
    "swoosh": "whoosh_motion",
    "swish": "whoosh_motion",
    "click": "click_mechanical",
    "switch": "click_mechanical",
    "clapping": "applause",
    "clap": "applause",
    "spraying": "spray",
    "aerosol": "spray",
}


def _structural(raw: str) -> str:
    """Lowercase, collapse non-alphanumeric runs to single underscores, strip edges."""

    return re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")


def normalize_tag(raw: str) -> str:
    """Normalize a captioner tag to a canonical id, or its structural form if unknown."""

    base = _structural(raw)
    if base in CANONICAL_TAGS:
        return base
    return _ALIASES.get(base, base)


def is_canonical(tag: str) -> bool:
    """Whether `tag` is one of the curated canonical classes."""

    return tag in CANONICAL_TAGS


def prompt_for(tag: str) -> str:
    """A Text-to-SFX prompt for `tag`: the curated one, or a sensible generic fallback."""

    canonical = TAG_PROMPTS.get(tag)
    if canonical is not None:
        return canonical
    return f"{tag.replace('_', ' ')} sound effect, realistic, isolated, no music"


__all__ = [
    "CANONICAL_TAGS",
    "TAG_PROMPTS",
    "is_canonical",
    "normalize_tag",
    "prompt_for",
]

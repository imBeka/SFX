"""Diegetic Foley layer (PF).

Turns P2's shared shot/motion artifacts plus a temporal video captioner into timestamped
diegetic `Event`s (family=DIEGETIC, type=FOLEY) with onsets snapped to motion peaks. Runs
parallel to the classical-CV pass and merges into one timeline in the P3 render engine.
"""

from __future__ import annotations

from autosfx.foley.engine import FoleyConfig, detect_foley_events
from autosfx.foley.taxonomy import CANONICAL_TAGS, normalize_tag, prompt_for

__all__ = [
    "CANONICAL_TAGS",
    "FoleyConfig",
    "detect_foley_events",
    "normalize_tag",
    "prompt_for",
]

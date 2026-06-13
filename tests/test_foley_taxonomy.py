"""Foley taxonomy normalization + prompt lookup (pure, deterministic)."""

from __future__ import annotations

import pytest

from autosfx.foley.taxonomy import (
    CANONICAL_TAGS,
    TAG_PROMPTS,
    is_canonical,
    normalize_tag,
    prompt_for,
)

# The five tags shipped before PF must remain canonical so the default mapping keeps routing
# them to GENERATE (guards tests/test_default_mapping.py).
_LEGACY_TAGS = {"water_pour", "footsteps", "impact", "door_close", "keyboard"}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("water_pour", "water_pour"),
        ("Water Pour", "water_pour"),
        ("Pouring Liquid", "water_pour"),
        ("pouring_water", "water_pour"),
        ("typing on keyboard", "keyboard"),
        ("Keyboard Typing", "keyboard"),
        ("walking", "footsteps"),
        ("THUD!!!", "impact"),
        ("door  slam", "door_close"),
        ("glass clinking", "glass_clink"),
        ("  whoosh  ", "whoosh_motion"),
        ("clap", "applause"),
    ],
)
def test_normalize_known_and_aliases(raw: str, expected: str) -> None:
    assert normalize_tag(raw) == expected


def test_unknown_tag_passes_through_structurally_normalized() -> None:
    assert normalize_tag("Dragon Roar!") == "dragon_roar"
    assert is_canonical("dragon_roar") is False


def test_legacy_tags_remain_canonical() -> None:
    assert _LEGACY_TAGS <= CANONICAL_TAGS


def test_prompt_for_every_canonical_tag_is_nonempty() -> None:
    for tag in CANONICAL_TAGS:
        assert prompt_for(tag).strip()
        assert TAG_PROMPTS[tag] == prompt_for(tag)


def test_prompt_for_unknown_tag_is_sensible_fallback() -> None:
    prompt = prompt_for("dragon_roar")
    assert "dragon roar" in prompt
    assert prompt != ""

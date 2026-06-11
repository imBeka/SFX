"""Mapping config — versioned, profile-keyed, with most-specific-match resolution."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from autosfx.schemas.event import EventType, Modifier
from autosfx.schemas.mapping import (
    MappingConfig,
    MappingProfile,
    MappingRule,
    ResolutionMode,
)


def _profile() -> MappingProfile:
    return MappingProfile(
        name="minimal",
        rules=[
            MappingRule(event_type=EventType.CLICK, sfx_category="ui_tap", sound_id="tap.default"),
            MappingRule(
                event_type=EventType.CLICK,
                modifiers=[Modifier.TOGGLE],
                sfx_category="ui_toggle",
                sound_id="toggle.flip",
            ),
            MappingRule(event_type=EventType.SCENE_TRANSITION, sfx_category="whoosh"),
        ],
    )


def test_config_parses_and_returns_default_profile() -> None:
    cfg = MappingConfig(default_profile="minimal", profiles=[_profile()])
    assert cfg.schema_version == 1
    assert cfg.get_profile().name == "minimal"


def test_resolve_prefers_most_specific_rule() -> None:
    profile = _profile()
    specific = profile.resolve(EventType.CLICK, [Modifier.TOGGLE])
    assert specific is not None and specific.sound_id == "toggle.flip"

    default = profile.resolve(EventType.CLICK, [Modifier.BUTTON])
    assert default is not None and default.sound_id == "tap.default"


def test_resolve_returns_none_when_no_rule() -> None:
    assert _profile().resolve(EventType.HOVER) is None


def test_default_profile_must_exist() -> None:
    with pytest.raises(ValidationError):
        MappingConfig(default_profile="missing", profiles=[_profile()])


def test_duplicate_profile_names_rejected() -> None:
    with pytest.raises(ValidationError):
        MappingConfig(default_profile="minimal", profiles=[_profile(), _profile()])


def test_get_unknown_profile_raises() -> None:
    cfg = MappingConfig(default_profile="minimal", profiles=[_profile()])
    with pytest.raises(KeyError):
        cfg.get_profile("nope")


def test_default_mix_is_subtle_accents() -> None:
    profile = _profile()
    assert profile.mix.mix_mode == "accents"
    assert profile.mix.duck is True


def test_resolve_tag_matches_diegetic_rule() -> None:
    profile = MappingProfile(
        name="foley",
        rules=[
            MappingRule(
                event_type=EventType.FOLEY,
                taxonomy_tag="water_pour",
                sfx_category="liquid",
                resolution_mode=ResolutionMode.GENERATE,
            ),
        ],
    )
    rule = profile.resolve_tag("water_pour")
    assert rule is not None and rule.resolution_mode is ResolutionMode.GENERATE
    assert profile.resolve_tag("footsteps") is None

"""The shipped default MappingConfig: validity and full EventType coverage."""

from __future__ import annotations

import pytest

from autosfx.schemas.event import EventType
from autosfx.schemas.mapping import ResolutionMode
from autosfx.sfx.default_mapping import default_mapping_config


def test_default_profile_is_accents() -> None:
    config = default_mapping_config()
    assert config.default_profile == "accents"
    assert config.get_profile().mix.mix_mode == "accents"
    assert config.get_profile("full").mix.mix_mode == "full"


@pytest.mark.parametrize("profile_name", ["accents", "full"])
@pytest.mark.parametrize("event_type", list(EventType))
def test_every_event_type_resolves(profile_name: str, event_type: EventType) -> None:
    profile = default_mapping_config().get_profile(profile_name)
    assert profile.resolve(event_type) is not None


def test_foley_tags_route_to_generate() -> None:
    profile = default_mapping_config().get_profile()
    for tag in ["water_pour", "footsteps", "impact", "door_close"]:
        rule = profile.resolve_tag(tag)
        assert rule is not None, tag
        assert rule.resolution_mode is ResolutionMode.GENERATE


def test_both_profiles_duck_by_default() -> None:
    config = default_mapping_config()
    for profile in config.profiles:
        assert profile.mix.duck is True
        assert profile.mix.duck_db == -12.0

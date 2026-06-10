"""Event → SFX mapping config (spec §8).

A declarative, versioned, profile-keyed table — config, not code — so new event types and
"sound themes" (Minimal / Game-y / ASMR) are added without touching the render engine. Phase 0
freezes the *schema*; the default profile's actual sound choices are content delivered in P3.

`MappingProfile.resolve()` does most-specific-match resolution (the rule sharing the most
modifiers with the event wins; a modifier-less rule is the type's default). This is config
resolution, not detection logic, so it belongs to the frozen contract.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autosfx.schemas.event import EventType, Modifier


class MappingRule(BaseModel):
    """One mapping entry: (event_type + optional modifiers) → an SFX category/sound."""

    model_config = ConfigDict(extra="forbid")

    event_type: EventType
    modifiers: list[Modifier] = Field(
        default_factory=list,
        description="Modifiers this rule matches; empty = default rule for the event type",
    )
    sfx_category: str
    sound_id: str | None = Field(
        default=None,
        description="Explicit sound id; if None the provider picks by category",
    )


class MappingProfile(BaseModel):
    """A named set of rules — i.e. a selectable sound theme."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str | None = None
    rules: list[MappingRule]

    def resolve(
        self, event_type: EventType, modifiers: list[Modifier] | None = None
    ) -> MappingRule | None:
        """Return the most specific rule matching `event_type` + `modifiers`, or None.

        A rule matches only if all of its modifiers are present on the event. Among matches,
        the one matching the most modifiers wins; ties favor the earlier rule.
        """

        have = set(modifiers or [])
        best: MappingRule | None = None
        best_score = -1
        for rule in self.rules:
            if rule.event_type != event_type:
                continue
            need = set(rule.modifiers)
            if not need <= have:
                continue
            if len(need) > best_score:
                best, best_score = rule, len(need)
        return best


class MappingConfig(BaseModel):
    """Versioned container of mapping profiles."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    default_profile: str
    profiles: list[MappingProfile]

    @model_validator(mode="after")
    def _check_profiles(self) -> MappingConfig:
        names = [p.name for p in self.profiles]
        if len(names) != len(set(names)):
            raise ValueError("profile names must be unique")
        if self.default_profile not in names:
            raise ValueError(
                f"default_profile {self.default_profile!r} is not among profiles {names!r}"
            )
        return self

    def get_profile(self, name: str | None = None) -> MappingProfile:
        """Return the named profile, or the configured default profile."""

        target = name or self.default_profile
        for profile in self.profiles:
            if profile.name == target:
                return profile
        raise KeyError(f"unknown mapping profile: {target!r}")


__all__ = ["MappingConfig", "MappingProfile", "MappingRule"]

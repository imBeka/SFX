"""Frozen data contracts (Phase 0).

Re-exports the public contract types so consumers can `from autosfx.schemas import Event`.
"""

from __future__ import annotations

from autosfx.schemas.event import (
    ALLOWED_MODIFIERS,
    DetectorSource,
    Event,
    EventType,
    Modifier,
    SfxResolution,
)
from autosfx.schemas.job import (
    TERMINAL_STATUSES,
    Job,
    JobStatus,
    MediaRef,
    OutputKind,
    OutputRef,
)
from autosfx.schemas.license import AssetProvenance, LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingConfig, MappingProfile, MappingRule

__all__ = [
    "ALLOWED_MODIFIERS",
    "TERMINAL_STATUSES",
    "AssetProvenance",
    "DetectorSource",
    "Event",
    "EventType",
    "Job",
    "JobStatus",
    "LicenseInfo",
    "LicenseSource",
    "MappingConfig",
    "MappingProfile",
    "MappingRule",
    "MediaRef",
    "Modifier",
    "OutputKind",
    "OutputRef",
    "SfxResolution",
]

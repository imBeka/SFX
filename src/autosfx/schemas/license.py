"""Licensing & provenance (roadmap correction C5).

Licensing lives in the data model from Phase 0 so render (P3) and providers (P8) populate it
natively instead of bolting it on after the fact. Every sourced sound carries a
`LicenseInfo`; every job records `AssetProvenance` for each asset it used, and each delivered
output carries a per-output license manifest.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class LicenseSource(StrEnum):
    """Where a sound asset originated. Mirrors the SFX provider tiers (spec §7.5)."""

    LOCAL_PACK = "local_pack"
    ELEVENLABS = "elevenlabs"
    EPIDEMIC = "epidemic"
    FREESOUND = "freesound"


class LicenseInfo(BaseModel):
    """License terms for a single sound asset.

    `attribution` is required text that must accompany the output for some sources
    (e.g. Freesound CC-BY); `terms` is a short, human-readable license label.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: LicenseSource
    terms: str
    attribution: str | None = None
    source_url: str | None = None
    license_id: str | None = None


class AssetProvenance(BaseModel):
    """Records that a specific asset was used in a job, and under what license."""

    model_config = ConfigDict(extra="forbid")

    asset_ref: str
    provider: LicenseSource
    license: LicenseInfo
    event_index: int | None = None


__all__ = ["AssetProvenance", "LicenseInfo", "LicenseSource"]

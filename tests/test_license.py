"""Licensing/provenance models (C5) — required fields, immutability, optional attribution."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from autosfx.schemas.license import AssetProvenance, LicenseInfo, LicenseSource


def test_license_requires_source_and_terms() -> None:
    with pytest.raises(ValidationError):
        LicenseInfo(source=LicenseSource.FREESOUND)  # missing terms


def test_license_is_frozen() -> None:
    lic = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="royalty-free")
    with pytest.raises(ValidationError):
        lic.terms = "changed"


def test_freesound_attribution_carried() -> None:
    lic = LicenseInfo(
        source=LicenseSource.FREESOUND,
        terms="CC-BY-4.0",
        attribution="Sound by user123 (freesound.org)",
        source_url="https://freesound.org/s/123/",
    )
    assert lic.attribution.startswith("Sound by")


def test_asset_provenance_links_license() -> None:
    prov = AssetProvenance(
        asset_ref="local://tap.default",
        provider=LicenseSource.LOCAL_PACK,
        license=LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="royalty-free"),
    )
    assert prov.license.source is LicenseSource.LOCAL_PACK

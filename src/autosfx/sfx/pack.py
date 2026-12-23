"""Sound pack manifest (P3, package-internal — not a frozen contract).

A pack is a directory of wav files plus a `manifest.json` describing each sound: its id,
mapping category, duration, and license. `LocalProvider` resolves events against this
manifest and trusts its `duration_ms` (no audio probing at resolve time), so the manifest
is the single source of truth about the pack's contents.

The bundled pack under `sfx/assets/pack` is generated once by `scripts/build_sfx_pack.py`
(ElevenLabs Text-to-SFX) and committed, so runtime and tests need no API key.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autosfx.schemas.license import LicenseInfo

BUNDLED_PACK_DIR = Path(__file__).resolve().parent / "assets" / "pack"


class SoundEntry(BaseModel):
    """One sound in the pack."""

    model_config = ConfigDict(extra="forbid")

    sound_id: str  # e.g. "click.button", "transition.whoosh"
    category: str  # matches MappingRule.sfx_category, e.g. "click", "whoosh"
    file: str  # wav filename relative to the pack dir
    duration_ms: int = Field(gt=0)
    sample_rate: int = Field(default=48000, gt=0)
    loopable: bool = False
    default_gain_db: float = 0.0
    license: LicenseInfo


class PackManifest(BaseModel):
    """The pack's `manifest.json` contents."""

    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    name: str
    sounds: list[SoundEntry]

    @model_validator(mode="after")
    def _check_unique_ids(self) -> PackManifest:
        ids = [s.sound_id for s in self.sounds]
        if len(ids) != len(set(ids)):
            dupes = sorted({i for i in ids if ids.count(i) > 1})
            raise ValueError(f"duplicate sound_id(s) in pack manifest: {dupes!r}")
        return self


def load_pack(pack_dir: str | Path) -> PackManifest:
    """Load and validate `{pack_dir}/manifest.json`; every referenced wav must exist."""

    pack_path = Path(pack_dir)
    manifest_path = pack_path / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"pack manifest not found: {manifest_path}")
    manifest = PackManifest.model_validate(json.loads(manifest_path.read_text(encoding="utf-8")))
    missing = [s.file for s in manifest.sounds if not (pack_path / s.file).is_file()]
    if missing:
        raise FileNotFoundError(f"pack {pack_path} is missing sound file(s): {missing!r}")
    return manifest


__all__ = ["BUNDLED_PACK_DIR", "PackManifest", "SoundEntry", "load_pack"]

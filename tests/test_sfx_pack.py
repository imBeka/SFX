"""Pack manifest models and loader (pure; packs built in tmp_path)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.sfx.pack import PackManifest, SoundEntry, load_pack

_LICENSE = LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="test")


def _entry(sound_id: str, *, file: str | None = None) -> SoundEntry:
    return SoundEntry(
        sound_id=sound_id,
        category=sound_id.split(".")[0],
        file=file or f"{sound_id}.wav",
        duration_ms=500,
        license=_LICENSE,
    )


def _write_pack(
    pack_dir: Path, manifest: PackManifest, *, skip_files: set[str] | None = None
) -> None:
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "manifest.json").write_text(json.dumps(manifest.model_dump(mode="json")))
    for sound in manifest.sounds:
        if sound.file not in (skip_files or set()):
            (pack_dir / sound.file).write_bytes(b"RIFF")


def test_manifest_round_trips(tmp_path: Path) -> None:
    manifest = PackManifest(name="t", sounds=[_entry("click.default"), _entry("ui.pop")])
    _write_pack(tmp_path, manifest)
    loaded = load_pack(tmp_path)
    assert loaded == manifest


def test_duplicate_sound_ids_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate sound_id"):
        PackManifest(name="t", sounds=[_entry("click.default"), _entry("click.default")])


def test_missing_manifest_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="manifest not found"):
        load_pack(tmp_path)


def test_missing_sound_file_raises(tmp_path: Path) -> None:
    manifest = PackManifest(name="t", sounds=[_entry("click.default"), _entry("ui.pop")])
    _write_pack(tmp_path, manifest, skip_files={"ui.pop.wav"})
    with pytest.raises(FileNotFoundError, match=r"ui\.pop\.wav"):
        load_pack(tmp_path)

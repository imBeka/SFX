"""Build the bundled SFX pack via the ElevenLabs Text-to-SFX API (one-time, P3).

For each catalog entry this script generates a cue from a text prompt, converts it to
48 kHz stereo PCM wav (via FfmpegRunner, so it works with dockerized ffmpeg), probes the
real duration, and writes `manifest.json`. The resulting pack directory is committed so
runtime and tests never need an API key.

Usage:
    AUTOSFX_ELEVENLABS_API_KEY=... uv run python scripts/build_sfx_pack.py [--out DIR]

Stdlib HTTP only — the `elevenlabs` SDK is a PF dependency, not a P3 one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from autosfx.config import get_settings
from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.media.probe import probe
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.sfx.pack import BUNDLED_PACK_DIR, PackManifest, SoundEntry

API_URL = "https://api.elevenlabs.io/v1/sound-generation"
SAMPLE_RATE = 48000

LICENSE = LicenseInfo(
    source=LicenseSource.ELEVENLABS,
    terms="royalty-free (ElevenLabs commercial license)",
    source_url="https://elevenlabs.io/terms-of-use",
)


@dataclass(frozen=True)
class CatalogEntry:
    sound_id: str
    category: str
    prompt: str
    duration_seconds: float
    loopable: bool = False
    default_gain_db: float = 0.0


CATALOG: list[CatalogEntry] = [
    CatalogEntry(
        "click.default",
        "click",
        "A single short clean UI mouse click, dry, no reverb, isolated",
        0.5,
    ),
    CatalogEntry(
        "click.button",
        "click",
        "A single satisfying soft button press click, slightly deeper UI tap, isolated",
        0.5,
    ),
    CatalogEntry(
        "typing.tick",
        "typing",
        "One single short laptop keyboard key press tick, isolated, dry",
        0.5,
    ),
    CatalogEntry(
        "typing.loop",
        "typing",
        "Fast continuous laptop keyboard typing, steady rhythm, seamless loop",
        2.0,
        loopable=True,
    ),
    CatalogEntry(
        "text.pop",
        "text_pop",
        "A soft quick UI bubble pop, small and subtle, isolated",
        0.5,
    ),
    CatalogEntry(
        "transition.whoosh",
        "whoosh",
        "A quick airy cinematic whoosh transition swish, clean",
        0.8,
    ),
    CatalogEntry(
        "transition.swell",
        "swell",
        "A soft cinematic riser swell that fades in and out smoothly",
        1.5,
    ),
    CatalogEntry(
        "ui.pop",
        "ui_pop",
        "A gentle single-note UI notification chime pop, subtle",
        0.6,
    ),
    CatalogEntry(
        "foley.generic",
        "foley_generic",
        "Subtle generic foley: soft cloth movement and light object handling, seamless loop",
        2.0,
        loopable=True,
    ),
]


def generate_sfx(api_key: str, entry: CatalogEntry) -> bytes:
    """Call ElevenLabs Text-to-SFX and return the generated mp3 bytes."""

    body = json.dumps(
        {
            "text": entry.prompt,
            "duration_seconds": entry.duration_seconds,
            "prompt_influence": 0.3,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        API_URL,
        data=body,
        headers={"xi-api-key": api_key, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return response.read()


async def transcode_and_probe(runner: FfmpegRunner, src: Path, dst: Path) -> int:
    """Convert `src` to 48 kHz stereo pcm_s16le wav at `dst`; return its duration in ms."""

    args = [
        "-y",
        "-hide_banner",
        "-i",
        str(src),
        "-ar",
        str(SAMPLE_RATE),
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]
    cmd = runner.build_render_cmd(args, paths=[str(src), str(dst)])
    rc, _, err = await runner.run(cmd, timeout=120)
    if rc != 0:
        raise RuntimeError(f"ffmpeg transcode failed for {src.name} (rc={rc}): {err.strip()}")
    info = await probe(runner, str(dst))
    if info.duration_ms is None:
        raise RuntimeError(f"could not probe duration of {dst.name}")
    return info.duration_ms


async def build(out_dir: Path) -> None:
    settings = get_settings()
    api_key = settings.elevenlabs_api_key
    if not api_key:
        sys.exit("AUTOSFX_ELEVENLABS_API_KEY is not set (env or .env) — cannot generate the pack")

    runner = FfmpegRunner.from_settings(settings)
    out_dir.mkdir(parents=True, exist_ok=True)

    sounds: list[SoundEntry] = []
    for entry in CATALOG:
        wav_name = f"{entry.sound_id}.wav"
        print(f"generating {entry.sound_id!r} ({entry.duration_seconds}s) …")
        mp3_path = out_dir / f"{entry.sound_id}.mp3"
        mp3_path.write_bytes(generate_sfx(api_key, entry))
        duration_ms = await transcode_and_probe(runner, mp3_path, out_dir / wav_name)
        mp3_path.unlink()
        sounds.append(
            SoundEntry(
                sound_id=entry.sound_id,
                category=entry.category,
                file=wav_name,
                duration_ms=duration_ms,
                sample_rate=SAMPLE_RATE,
                loopable=entry.loopable,
                default_gain_db=entry.default_gain_db,
                license=LICENSE,
            )
        )

    manifest = PackManifest(name="autosfx-default", sounds=sounds)
    manifest_json = json.dumps(manifest.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"
    (out_dir / "manifest.json").write_text(manifest_json, encoding="utf-8")
    print(f"wrote {len(sounds)} sounds + manifest.json to {out_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BUNDLED_PACK_DIR, help="pack output dir")
    args = parser.parse_args()
    asyncio.run(build(args.out))


if __name__ == "__main__":
    main()

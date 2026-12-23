"""ffmpeg filtergraph construction for the render stage (P3).

Pure and deterministic: `build_render_plan` turns placed cues + mix settings into one
ffmpeg invocation with a single `-filter_complex` and three outputs — the combined video,
the full audio mix, and the SFX-only stem (the three `OutputKind`s).

ffmpeg specifics this builder is careful about (wrong defaults are silent quality bugs):
- `amix` defaults to `normalize=1`, scaling every input by 1/N — always `normalize=0`,
  with an `alimiter` guard against clipping.
- `adelay` without `all=1` delays only the first channel (stereo smear).
- `aloop` is sample-domain and needs an explicit `size`; it must run after `aformat`
  (known rate) and before `atrim`.
- All second values are rendered with fixed 3-decimal precision so graphs are stable
  under snapshot tests.
"""

from __future__ import annotations

import os

from pydantic import BaseModel, ConfigDict

from autosfx.render.timeline import PlacedCue
from autosfx.schemas.mapping import MixSettings

SAMPLE_RATE = 48000
_AFORMAT = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo"
_ANULLSRC = f"anullsrc=channel_layout=stereo:sample_rate={SAMPLE_RATE}"
_ALOOP_SIZE = 2147483647  # int32 max samples ≈ 12 h at 48 kHz; aloop default size=0 = no loop
_LIMITER = "alimiter=limit=0.891"  # ≈ -1 dBFS ceiling on the summed SFX bus
_ACCENTS_SFX_GAIN_DB = -6.0  # 'accents' tucks the SFX bus under the original audio

COMBINED_FILENAME = "combined.mp4"
FULL_MIX_FILENAME = "full_mix.m4a"
SFX_STEM_FILENAME = "sfx_stem.m4a"


class RenderPlan(BaseModel):
    """A fully composed ffmpeg invocation (argv tail + the paths it touches)."""

    model_config = ConfigDict(extra="forbid")

    args: list[str]
    filter_complex: str
    input_paths: list[str]
    combined_path: str
    full_mix_path: str
    sfx_stem_path: str

    @property
    def output_paths(self) -> list[str]:
        return [self.combined_path, self.full_mix_path, self.sfx_stem_path]

    @property
    def mount_paths(self) -> list[str]:
        return [*self.input_paths, *self.output_paths]


def _sec(ms: int) -> str:
    return f"{ms / 1000:.3f}"


def _cue_chain(cue: PlacedCue, input_idx: int, label: str) -> str:
    steps = [_AFORMAT]
    if cue.loop:
        steps.append(f"aloop=loop=-1:size={_ALOOP_SIZE}")
    steps.append(f"atrim=duration={_sec(cue.duration_ms)}")
    if not cue.loop and (
        cue.source_duration_ms is None or cue.source_duration_ms < cue.duration_ms
    ):
        steps.append(f"apad=whole_dur={_sec(cue.duration_ms)}")
    if cue.gain_db != 0.0:
        steps.append(f"volume={cue.gain_db:.1f}dB")
    if cue.fade_in_ms > 0:
        steps.append(f"afade=t=in:st=0:d={_sec(cue.fade_in_ms)}")
    if cue.fade_out_ms > 0:
        fade_start_ms = cue.duration_ms - cue.fade_out_ms
        steps.append(f"afade=t=out:st={_sec(fade_start_ms)}:d={_sec(cue.fade_out_ms)}")
    steps.append(f"adelay={cue.onset_ms}:all=1")
    return f"[{input_idx}:a]" + ",".join(steps) + f"[{label}]"


def _duck_enable(cues: list[PlacedCue]) -> str:
    windows = [c for c in cues if c.duck]
    return "+".join(f"between(t,{_sec(c.onset_ms)},{_sec(c.end_ms)})" for c in windows)


def build_render_plan(
    cues: list[PlacedCue],
    *,
    video_path: str,
    out_dir: str,
    has_audio: bool,
    video_duration_ms: int,
    mix: MixSettings,
) -> RenderPlan:
    """Build the single-invocation, three-output render plan for `cues` over `video_path`.

    With zero cues the SFX bus is silence so all three outputs still render. All paths in
    the plan are absolute (docker mode bind-mounts each path's parent directory).
    """

    video_path = os.path.abspath(video_path)
    out_dir = os.path.abspath(out_dir)
    combined_path = os.path.join(out_dir, COMBINED_FILENAME)
    full_mix_path = os.path.join(out_dir, FULL_MIX_FILENAME)
    sfx_stem_path = os.path.join(out_dir, SFX_STEM_FILENAME)
    vid = _sec(video_duration_ms)
    fit_video = f"apad=whole_dur={vid},atrim=duration={vid}"

    parts: list[str] = []

    # ── SFX bus: per-cue chains summed into [sfxall] ──────────────────────────
    labels = [f"c{k}" for k in range(len(cues))]
    parts.extend(_cue_chain(cue, k + 1, labels[k]) for k, cue in enumerate(cues))
    if not cues:
        parts.append(f"{_ANULLSRC},atrim=duration={vid}[sfxall]")
    elif len(cues) == 1:
        parts.append(f"[c0]{_LIMITER},{fit_video}[sfxall]")
    else:
        srcs = "".join(f"[{label}]" for label in labels)
        parts.append(
            f"{srcs}amix=inputs={len(cues)}:normalize=0:dropout_transition=0,"
            f"{_LIMITER},{fit_video}[sfxall]"
        )

    # ── Bed: original audio (or silence), optionally ducked under the cues ────
    duck_enable = _duck_enable(cues) if mix.duck else ""
    sidechain = bool(mix.sidechain and duck_enable)
    sfx_splits = ["sfx_out", "sfx_mix"] + (["sfx_key"] if sidechain else [])
    parts.append(f"[sfxall]asplit={len(sfx_splits)}" + "".join(f"[{s}]" for s in sfx_splits))

    if has_audio:
        parts.append(f"[0:a]{_AFORMAT},{fit_video}[bed0]")
    else:
        parts.append(f"{_ANULLSRC},atrim=duration={vid}[bed0]")

    if sidechain:
        parts.append(
            "[bed0][sfx_key]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[bed]"
        )
    elif duck_enable:
        parts.append(f"[bed0]volume=volume={mix.duck_db:.1f}dB:enable='{duck_enable}'[bed]")
    else:
        parts.append("[bed0]anull[bed]")

    # ── Full mix: bed + (profile-leveled) SFX ─────────────────────────────────
    if mix.mix_mode == "accents":
        parts.append(f"[sfx_mix]volume={_ACCENTS_SFX_GAIN_DB:.1f}dB[sfx_lvl]")
    else:
        parts.append("[sfx_mix]anull[sfx_lvl]")
    parts.append("[bed][sfx_lvl]amix=inputs=2:duration=first:normalize=0[fullall]")
    parts.append("[fullall]asplit=2[full_v][full_a]")

    filter_complex = ";".join(parts)

    input_paths = [video_path, *(cue.source_path for cue in cues)]
    args = ["-y", "-hide_banner"]
    for path in input_paths:
        args += ["-i", path]
    args += ["-filter_complex", filter_complex]
    args += [
        # combined: source video stream untouched, full mix as audio
        *("-map", "0:v:0", "-map", "[full_v]"),
        *("-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"),
        combined_path,
        *("-map", "[full_a]", "-c:a", "aac", "-b:a", "192k", full_mix_path),
        *("-map", "[sfx_out]", "-c:a", "aac", "-b:a", "192k", sfx_stem_path),
    ]

    return RenderPlan(
        args=args,
        filter_complex=filter_complex,
        input_paths=input_paths,
        combined_path=combined_path,
        full_mix_path=full_mix_path,
        sfx_stem_path=sfx_stem_path,
    )


__all__ = [
    "COMBINED_FILENAME",
    "FULL_MIX_FILENAME",
    "SFX_STEM_FILENAME",
    "RenderPlan",
    "build_render_plan",
]

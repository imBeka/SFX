"""Filtergraph / argv construction (pure, deterministic; no ffmpeg execution)."""

from __future__ import annotations

from autosfx.media.ffmpeg import FfmpegRunner
from autosfx.render.filtergraph import RenderPlan, build_render_plan
from autosfx.render.timeline import PlacedCue
from autosfx.schemas.event import EventFamily, EventType
from autosfx.schemas.mapping import MixSettings

_VIDEO = "/media/video.mp4"
_OUT = "/media/out"
_VIDEO_MS = 10_000


def _cue(
    *,
    onset_ms: int = 1000,
    duration_ms: int = 500,
    source_duration_ms: int | None = 500,
    gain_db: float = 0.0,
    fade_in_ms: int = 0,
    fade_out_ms: int = 0,
    loop: bool = False,
    duck: bool = False,
    event_index: int = 0,
    source_path: str = "/pack/click.wav",
) -> PlacedCue:
    return PlacedCue(
        onset_ms=onset_ms,
        duration_ms=duration_ms,
        source_path=source_path,
        source_duration_ms=source_duration_ms,
        gain_db=gain_db,
        fade_in_ms=fade_in_ms,
        fade_out_ms=fade_out_ms,
        loop=loop,
        duck=duck,
        event_index=event_index,
        event_type=EventType.CLICK,
        event_family=EventFamily.SYMBOLIC,
    )


def _plan(cues: list[PlacedCue], *, has_audio: bool = False, mix: MixSettings | None = None):
    return build_render_plan(
        cues,
        video_path=_VIDEO,
        out_dir=_OUT,
        has_audio=has_audio,
        video_duration_ms=_VIDEO_MS,
        mix=mix or MixSettings(),
    )


def test_two_cue_graph_snapshot() -> None:
    cues = [
        _cue(onset_ms=1000, duration_ms=500, event_index=0),
        _cue(
            onset_ms=3000,
            duration_ms=2000,
            source_duration_ms=800,
            gain_db=-3.0,
            fade_in_ms=30,
            fade_out_ms=120,
            loop=True,
            duck=True,
            event_index=1,
            source_path="/pack/foley.wav",
        ),
    ]
    plan = _plan(cues, has_audio=False, mix=MixSettings())  # accents, duck on
    fmt = "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo"
    expected = ";".join(
        [
            f"[1:a]{fmt},atrim=duration=0.500,adelay=1000:all=1[c0]",
            (
                f"[2:a]{fmt},aloop=loop=-1:size=2147483647,atrim=duration=2.000,"
                "volume=-3.0dB,afade=t=in:st=0:d=0.030,afade=t=out:st=1.880:d=0.120,"
                "adelay=3000:all=1[c1]"
            ),
            (
                "[c0][c1]amix=inputs=2:normalize=0:dropout_transition=0,"
                "alimiter=limit=0.891,apad=whole_dur=10.000,atrim=duration=10.000[sfxall]"
            ),
            "[sfxall]asplit=2[sfx_out][sfx_mix]",
            "anullsrc=channel_layout=stereo:sample_rate=48000,atrim=duration=10.000[bed0]",
            "[bed0]volume=volume=-12.0dB:enable='between(t,3.000,5.000)'[bed]",
            "[sfx_mix]volume=-6.0dB[sfx_lvl]",
            "[bed][sfx_lvl]amix=inputs=2:duration=first:normalize=0[fullall]",
            "[fullall]asplit=2[full_v][full_a]",
        ]
    )
    assert plan.filter_complex == expected


def test_argv_has_one_invocation_three_outputs() -> None:
    plan = _plan([_cue()])
    assert plan.args.count("-filter_complex") == 1
    assert plan.args.count("-c:v") == 1
    assert plan.args[plan.args.index("-c:v") + 1] == "copy"
    assert plan.combined_path == f"{_OUT}/combined.mp4"
    assert plan.full_mix_path == f"{_OUT}/full_mix.m4a"
    assert plan.sfx_stem_path == f"{_OUT}/sfx_stem.m4a"
    for path in plan.output_paths:
        assert path in plan.args
    assert plan.args.count("-map") == 4  # video + full_v, full_a, sfx_out
    assert plan.mount_paths == [_VIDEO, "/pack/click.wav", *plan.output_paths]


def test_adelay_always_delays_all_channels() -> None:
    plan = _plan([_cue()])
    assert "adelay=1000:all=1" in plan.filter_complex


def test_amix_never_normalizes() -> None:
    plan = _plan([_cue(event_index=0), _cue(onset_ms=4000, event_index=1)])
    assert "normalize=0" in plan.filter_complex
    assert "normalize=1" not in plan.filter_complex


def test_loop_cue_uses_aloop_before_atrim() -> None:
    plan = _plan([_cue(loop=True, duration_ms=2000, source_duration_ms=500)])
    graph = plan.filter_complex
    assert "aloop=loop=-1:size=2147483647" in graph
    assert graph.index("aloop") < graph.index("atrim")
    assert "apad" not in graph.split(";")[0]  # looped cues don't pad


def test_short_one_shot_padded_to_duration() -> None:
    plan = _plan([_cue(duration_ms=1000, source_duration_ms=400)])
    assert "apad=whole_dur=1.000" in plan.filter_complex.split(";")[0]


def test_original_audio_bed_when_present() -> None:
    plan = _plan([_cue()], has_audio=True)
    assert "[0:a]" in plan.filter_complex
    bed_part = next(p for p in plan.filter_complex.split(";") if p.endswith("[bed0]"))
    assert bed_part.startswith("[0:a]")


def test_silent_bed_when_video_has_no_audio() -> None:
    plan = _plan([_cue()], has_audio=False)
    bed_part = next(p for p in plan.filter_complex.split(";") if p.endswith("[bed0]"))
    assert bed_part.startswith("anullsrc")


def test_duck_windows_cover_each_ducking_cue() -> None:
    cues = [
        _cue(onset_ms=1000, duration_ms=500, duck=True, event_index=0),
        _cue(onset_ms=4000, duration_ms=1000, duck=True, event_index=1),
        _cue(onset_ms=7000, duration_ms=500, duck=False, event_index=2),
    ]
    plan = _plan(cues, mix=MixSettings(duck=True, duck_db=-12.0))
    assert "between(t,1.000,1.500)+between(t,4.000,5.000)" in plan.filter_complex
    assert "between(t,7.000" not in plan.filter_complex


def test_no_duck_when_profile_disables_it() -> None:
    plan = _plan([_cue(duck=True)], mix=MixSettings(duck=False))
    assert "between(t," not in plan.filter_complex
    assert "[bed0]anull[bed]" in plan.filter_complex


def test_sidechain_variant() -> None:
    plan = _plan([_cue(duck=True)], mix=MixSettings(duck=True, sidechain=True))
    assert "sidechaincompress" in plan.filter_complex
    assert "asplit=3[sfx_out][sfx_mix][sfx_key]" in plan.filter_complex


def test_full_mix_mode_keeps_sfx_at_unity() -> None:
    accents = _plan([_cue()], mix=MixSettings(mix_mode="accents"))
    full = _plan([_cue()], mix=MixSettings(mix_mode="full"))
    assert "[sfx_mix]volume=-6.0dB[sfx_lvl]" in accents.filter_complex
    assert "[sfx_mix]anull[sfx_lvl]" in full.filter_complex


def test_zero_cues_still_renders_three_outputs() -> None:
    plan = _plan([])
    assert isinstance(plan, RenderPlan)
    assert "anullsrc" in plan.filter_complex
    assert len(plan.output_paths) == 3
    assert plan.input_paths == [_VIDEO]


def test_docker_render_cmd_mounts_all_parents() -> None:
    plan = _plan([_cue()])
    cmd = FfmpegRunner(mode="docker", docker_image="img:1").build_render_cmd(
        plan.args, paths=plan.mount_paths
    )
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "/media:/media" in cmd
    assert "/pack:/pack" in cmd
    assert f"{_OUT}:{_OUT}" in cmd
    assert cmd[cmd.index("--entrypoint") + 1] == "ffmpeg"


def test_local_render_cmd_calls_binary() -> None:
    plan = _plan([_cue()])
    cmd = FfmpegRunner(mode="local").build_render_cmd(plan.args, paths=plan.mount_paths)
    assert cmd[0] == "ffmpeg"
    assert "docker" not in cmd

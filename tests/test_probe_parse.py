"""Pure ffprobe-JSON parsing (no ffprobe execution)."""

from __future__ import annotations

from autosfx.media.probe import parse_probe_json


def test_cfr_video() -> None:
    data = {
        "streams": [
            {
                "codec_type": "video",
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "30/1",
                "r_frame_rate": "30/1",
                "codec_name": "h264",
                "nb_frames": "90",
            }
        ],
        "format": {"duration": "3.0"},
    }
    info = parse_probe_json(data)
    assert info.width == 1920
    assert info.height == 1080
    assert info.avg_fps == 30.0
    assert info.r_fps == 30.0
    assert info.is_vfr is False
    assert info.duration_ms == 3000
    assert info.nb_frames == 90
    assert info.video_codec == "h264"


def test_vfr_detected() -> None:
    data = {
        "streams": [
            {
                "codec_type": "video",
                "width": 1280,
                "height": 720,
                "avg_frame_rate": "24000/1001",
                "r_frame_rate": "30/1",
            }
        ],
        "format": {"duration": "2.0"},
    }
    assert parse_probe_json(data).is_vfr is True


def test_audio_only_has_no_dimensions() -> None:
    data = {
        "streams": [{"codec_type": "audio", "codec_name": "aac"}],
        "format": {"duration": "1.5"},
    }
    info = parse_probe_json(data)
    assert info.width is None
    assert info.height is None
    assert info.duration_ms == 1500
    assert info.is_vfr is False
    assert info.audio_codec == "aac"
    assert info.has_audio is True


def test_video_without_audio_stream() -> None:
    data = {
        "streams": [{"codec_type": "video", "width": 640, "height": 360}],
        "format": {"duration": "2.0"},
    }
    info = parse_probe_json(data)
    assert info.audio_codec is None
    assert info.has_audio is False


def test_video_with_audio_stream() -> None:
    data = {
        "streams": [
            {"codec_type": "video", "width": 640, "height": 360},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "2.0"},
    }
    info = parse_probe_json(data)
    assert info.audio_codec == "aac"
    assert info.has_audio is True


def test_zero_denominator_fraction_is_none() -> None:
    data = {
        "streams": [
            {
                "codec_type": "video",
                "avg_frame_rate": "0/0",
                "r_frame_rate": "0/0",
                "width": 640,
                "height": 480,
            }
        ],
        "format": {},
    }
    info = parse_probe_json(data)
    assert info.avg_fps is None
    assert info.r_fps is None
    assert info.is_vfr is False  # indeterminate rate is treated as constant

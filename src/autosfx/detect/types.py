"""Detection-layer types (P2).

`DetectionConfig` keeps every CV knob local to this package — global `Settings` stays
untouched. `Shot` and `MotionCurve` are the shared artifacts the Foley workstream (PF)
consumes: shot boundaries feed `VisionProvider.caption_segment()` and the motion curve is the
"when" signal for transition accents and Foley onset alignment (spec §15.4/§15.7). They are
package-level models, not frozen contracts — they do not join `schemas/export.py` in P2.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from autosfx.schemas.event import Event


class DetectionConfig(BaseModel):
    """Tunable thresholds for the deterministic detectors. Defaults match the golden eval."""

    model_config = ConfigDict(extra="forbid")

    # ── Transitions (PySceneDetect cuts + luma-curve fades) ───────────────────
    content_threshold: float = Field(default=27.0, gt=0)
    min_scene_len_frames: int = Field(default=15, ge=1)
    fade_luma_floor: float = Field(
        default=4.0, ge=0, description="Mean luma at/below this counts as 'black'"
    )
    fade_relative_drop: float = Field(
        default=0.99, gt=0, le=1, description="Fade onset = first frame with luma < base*this"
    )
    fade_min_frames: int = Field(default=5, ge=2, description="Minimum fade ramp length")

    # ── Motion curve (Farnebäck dense flow on downscaled gray) ────────────────
    motion_downscale_width: int = Field(default=160, ge=32)
    motion_peak_floor: float = Field(
        default=0.2, ge=0, le=1, description="Minimum normalized intensity for an onset peak"
    )

    # ── Conditional UI mode: cursor gate / clicks / text ──────────────────────
    cursor_match_threshold: float = Field(
        default=0.10, gt=0, description="TM_SQDIFF_NORMED at/below this is a cursor match"
    )
    cursor_presence_min_fraction: float = Field(
        default=0.3, gt=0, le=1, description="Fraction of sampled frames that must match"
    )
    cursor_sample_stride: int = Field(default=5, ge=1, description="Match every Nth frame")
    click_stationary_px: float = Field(default=2.0, ge=0)
    click_window_frames: int = Field(default=5, ge=1)
    click_burst_radius_px: int = Field(default=40, ge=1)
    click_burst_min_pixels: int = Field(
        default=30, ge=1, description="Changed pixels near the cursor that count as feedback"
    )
    click_merge_frames: int = Field(
        default=15, ge=1, description="Bursts closer than this collapse into one click"
    )
    text_diff_threshold: int = Field(default=25, ge=1, le=255)
    text_min_stable_frames: int = Field(default=10, ge=1)
    text_min_region_px: int = Field(default=200, ge=1)
    text_max_region_frac: float = Field(default=0.2, gt=0, le=1)
    text_min_aspect: float = Field(
        default=1.5, gt=0, description="Region width/height must exceed this (text is wide)"
    )
    text_cursor_exclusion_px: int = Field(
        default=60, ge=0, description="Ignore regions this close to the cursor (it moves)"
    )


class Shot(BaseModel):
    """One shot (segment between transitions) — the artifact PF feeds to caption_segment()."""

    model_config = ConfigDict(extra="forbid")

    start_frame: int = Field(ge=0)
    end_frame: int = Field(ge=0, description="Exclusive: first frame after the shot")
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)


class MotionCurve(BaseModel):
    """Per-frame motion intensity in [0,1] plus onset peaks (spec §15.4 'when' signal)."""

    model_config = ConfigDict(extra="forbid")

    intensities: list[float] = Field(default_factory=list)
    peak_frames: list[int] = Field(default_factory=list)

    def at(self, frame_idx: int) -> float | None:
        """Intensity at `frame_idx`, or None when the curve is empty/out of range."""

        if 0 <= frame_idx < len(self.intensities):
            return self.intensities[frame_idx]
        return None


class DetectionResult(BaseModel):
    """Everything the deterministic pass produces for one video."""

    model_config = ConfigDict(extra="forbid")

    events: list[Event] = Field(default_factory=list)
    shots: list[Shot] = Field(default_factory=list)
    motion: MotionCurve = Field(default_factory=MotionCurve)
    cursor_present: bool = False


__all__ = ["DetectionConfig", "DetectionResult", "MotionCurve", "Shot"]

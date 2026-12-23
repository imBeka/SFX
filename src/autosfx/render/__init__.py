"""Render engine: timeline placement, ffmpeg filtergraph, and the render orchestrator (P3)."""

from autosfx.render.engine import RenderResult, render
from autosfx.render.filtergraph import RenderPlan, build_render_plan
from autosfx.render.timeline import PlacedCue, build_timeline, merge_cues

__all__ = [
    "PlacedCue",
    "RenderPlan",
    "RenderResult",
    "build_render_plan",
    "build_timeline",
    "merge_cues",
    "render",
]

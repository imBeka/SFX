"""Vision provider interface (roadmap §P0).

The seam for the *selective* VLM classifier (P5: Gemini; P8: self-hosted Qwen + routing).
Only ambiguous CV candidates are sent here, so the contract is deliberately small:
`classify(frame, before_after_window, prompt) -> {label, confidence}`.

Frames are passed by **reference** (path or object-store key), not as decoded arrays, so the
contract stays serializable and free of OpenCV/numpy in Phase 0. `classify` is async because
providers are network-backed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from pydantic import BaseModel, ConfigDict, Field


class FrameWindow(BaseModel):
    """The before/after frame context around a candidate frame (spec §12 step 6)."""

    model_config = ConfigDict(extra="forbid")

    frames: list[str] = Field(
        default_factory=list,
        description="Ordered frame references (paths/keys) surrounding the candidate",
    )
    center_index: int = Field(default=0, ge=0, description="Index of the candidate within `frames`")


class VisionResult(BaseModel):
    """A classifier verdict for one candidate."""

    model_config = ConfigDict(extra="forbid")

    label: str
    confidence: float = Field(ge=0.0, le=1.0)
    raw: dict | None = Field(default=None, description="Optional provider-native response")


class VisionProvider(ABC):
    """Classify whether/what semantic UI event a candidate frame represents."""

    name: str = "abstract"

    @abstractmethod
    async def classify(
        self, frame: str, before_after_window: FrameWindow | None, prompt: str
    ) -> VisionResult:
        """Return a `{label, confidence}` verdict for the candidate `frame`."""
        raise NotImplementedError


class StubVisionProvider(VisionProvider):
    """Phase 0 placeholder returning a deterministic 'unclassified' verdict."""

    name = "stub_vision"

    async def classify(
        self, frame: str, before_after_window: FrameWindow | None, prompt: str
    ) -> VisionResult:
        return VisionResult(label="unclassified", confidence=0.0)


__all__ = ["FrameWindow", "StubVisionProvider", "VisionProvider", "VisionResult"]

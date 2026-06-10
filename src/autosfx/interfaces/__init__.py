"""Provider interfaces (Phase 0).

The swappable seams for SFX sourcing and vision classification, with Phase 0 stub
implementations.
"""

from __future__ import annotations

from autosfx.interfaces.sfx_provider import (
    AudioRef,
    SFXProvider,
    SfxResolutionResult,
    StubLocalProvider,
)
from autosfx.interfaces.vision_provider import (
    FrameWindow,
    StubVisionProvider,
    VisionProvider,
    VisionResult,
)

__all__ = [
    "AudioRef",
    "FrameWindow",
    "SFXProvider",
    "SfxResolutionResult",
    "StubLocalProvider",
    "StubVisionProvider",
    "VisionProvider",
    "VisionResult",
]

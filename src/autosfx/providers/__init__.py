"""Network-backed providers for the Foley layer (PF).

`GeminiProvider` implements the temporal-captioning `VisionProvider`; `ElevenLabsProvider`
implements the generative `SFXProvider` for GENERATE rules. Both are optional — they need API
keys and are only constructed when the worker has them configured.
"""

from __future__ import annotations

from autosfx.providers.elevenlabs import ElevenLabsProvider
from autosfx.providers.gemini import GeminiProvider

__all__ = ["ElevenLabsProvider", "GeminiProvider"]

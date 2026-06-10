"""Auto-SFX Telegram Bot.

Phase 0 exposes the frozen, cross-cutting contracts that every later workstream
(transport, detection, render) builds against. Importing this package must have no
side effects beyond making the contract types available.
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]

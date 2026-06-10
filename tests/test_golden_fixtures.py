"""Every golden event file validates against the frozen Event schema.

Golden files (`fixtures/golden/*.events.json`) are the ground-truth event lists the P2
detector will be measured against (±1 frame, transition recall ≥0.9). Keeping them schema-valid
in Phase 0 guarantees the detector has a stable target to build toward.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from autosfx.schemas.event import Event

GOLDEN_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "golden"
GOLDEN_FILES = sorted(GOLDEN_DIR.glob("*.events.json"))


def test_golden_dir_has_files() -> None:
    assert GOLDEN_FILES, f"no golden event files found in {GOLDEN_DIR}"


@pytest.mark.parametrize("path", GOLDEN_FILES, ids=lambda p: p.name)
def test_golden_file_validates(path: Path) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(payload, dict) and "events" in payload, "expected {'events': [...]}"
    events = [Event.model_validate(item) for item in payload["events"]]
    assert events, f"{path.name} contains no events"
    # pts_ms must be monotonically non-decreasing (events are time-ordered).
    pts = [e.pts_ms for e in events]
    assert pts == sorted(pts), f"{path.name} events are not time-ordered"

"""Export the frozen contracts as JSON Schema.

Run with `python -m autosfx.schemas.export` to (re)write the `.schema.json` files under
`src/autosfx/jsonschema/`. Output is deterministic (sorted keys, trailing newline) so CI can
assert no drift between the models and the committed schemas.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from autosfx.interfaces.sfx_provider import SfxResolutionResult
from autosfx.interfaces.vision_provider import CaptionEvent, VideoSegmentRef, VisionResult
from autosfx.schemas.event import Event
from autosfx.schemas.job import Job
from autosfx.schemas.mapping import MappingConfig

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "jsonschema"

# Schema name → model. These are the externally meaningful contract roots.
MODELS: dict[str, type[BaseModel]] = {
    "caption_event": CaptionEvent,
    "event": Event,
    "job": Job,
    "mapping_config": MappingConfig,
    "sfx_resolution_result": SfxResolutionResult,
    "video_segment_ref": VideoSegmentRef,
    "vision_result": VisionResult,
}


def render() -> dict[str, str]:
    """Return {schema_name: deterministic JSON text} for every contract model."""

    return {
        name: json.dumps(model.model_json_schema(), indent=2, sort_keys=True) + "\n"
        for name, model in MODELS.items()
    }


def write(output_dir: Path = OUTPUT_DIR) -> list[Path]:
    """Write all schema files to `output_dir` and return the paths written."""

    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name, text in render().items():
        path = output_dir / f"{name}.schema.json"
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def main() -> None:
    for path in write():
        print(f"wrote {path}")


if __name__ == "__main__":
    main()

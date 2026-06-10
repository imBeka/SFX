"""JSON Schema export has no drift from the pydantic models.

If this fails, regenerate with `uv run python -m autosfx.schemas.export` and commit the result.
"""

from __future__ import annotations

from autosfx.schemas.export import OUTPUT_DIR, render


def test_exported_schemas_match_models() -> None:
    rendered = render()
    for name, text in rendered.items():
        path = OUTPUT_DIR / f"{name}.schema.json"
        assert path.exists(), f"missing {path.name}; run `python -m autosfx.schemas.export`"
        assert path.read_text(encoding="utf-8") == text, (
            f"{path.name} is stale; run `python -m autosfx.schemas.export`"
        )

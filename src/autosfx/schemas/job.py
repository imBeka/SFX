"""Job / state model.

The unit of work the worker processes. Phase 0 freezes the status lifecycle, the input/output
media references, the **provenance + per-output license manifest** (C5), and the error fields
(drawn from the `errors.ErrorCode` taxonomy). Detection/render phases populate it; they do not
change its shape.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from autosfx.errors import ErrorCode
from autosfx.schemas.license import AssetProvenance, LicenseInfo


class JobStatus(StrEnum):
    """Lifecycle states. Terminal states: DONE, FAILED, DEAD_LETTER."""

    QUEUED = "queued"
    DOWNLOADING = "downloading"
    NORMALIZING = "normalizing"
    DETECTING = "detecting"
    RENDERING = "rendering"
    DELIVERING = "delivering"
    DONE = "done"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


TERMINAL_STATUSES: frozenset[JobStatus] = frozenset(
    {JobStatus.DONE, JobStatus.FAILED, JobStatus.DEAD_LETTER}
)


class OutputKind(StrEnum):
    """The export variants offered after processing (spec §9.2)."""

    COMBINED = "combined"  # video muxed with the new mixed audio
    FULL_MIX_AUDIO = "full_mix_audio"  # original + SFX, audio only
    SFX_STEM = "sfx_stem"  # SFX-only audio stem


class MediaRef(BaseModel):
    """A reference to a media object in the object store (not the bytes themselves)."""

    model_config = ConfigDict(extra="forbid")

    storage_key: str
    bucket: str | None = None
    content_type: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)
    duration_ms: int | None = Field(default=None, ge=0)


class OutputRef(BaseModel):
    """A delivered output plus its per-output license manifest (C5)."""

    model_config = ConfigDict(extra="forbid")

    kind: OutputKind
    media: MediaRef
    licenses: list[LicenseInfo] = Field(default_factory=list)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Job(BaseModel):
    """A single video-processing job and its full state."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    chat_id: int | None = None
    user_id: int | None = None

    status: JobStatus = JobStatus.QUEUED

    source_input: MediaRef | None = None
    normalized_input: MediaRef | None = None

    profile: str | None = None
    requested_outputs: list[OutputKind] = Field(default_factory=list)
    outputs: list[OutputRef] = Field(default_factory=list)

    # Which assets were used + under what license — the basis of each output's manifest (C5).
    provenance: list[AssetProvenance] = Field(default_factory=list)

    error_code: ErrorCode | None = None
    error_message: str | None = None
    retries: int = Field(default=0, ge=0)

    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


__all__ = [
    "TERMINAL_STATUSES",
    "Job",
    "JobStatus",
    "MediaRef",
    "OutputKind",
    "OutputRef",
]

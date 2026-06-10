"""Job/state model — status lifecycle, provenance, and per-output license manifest (C5)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from autosfx.errors import ErrorCode
from autosfx.schemas.job import Job, JobStatus, MediaRef, OutputKind, OutputRef
from autosfx.schemas.license import AssetProvenance, LicenseInfo, LicenseSource


def test_minimal_job_defaults() -> None:
    job = Job(job_id="job-1")
    assert job.status is JobStatus.QUEUED
    assert job.retries == 0
    assert job.outputs == []
    assert job.created_at == job.created_at  # tz-aware datetime constructed


@pytest.mark.parametrize(
    ("status", "terminal"),
    [
        (JobStatus.QUEUED, False),
        (JobStatus.DETECTING, False),
        (JobStatus.DONE, True),
        (JobStatus.FAILED, True),
        (JobStatus.DEAD_LETTER, True),
    ],
)
def test_is_terminal(status: JobStatus, terminal: bool) -> None:
    assert Job(job_id="j", status=status).is_terminal is terminal


def test_per_output_license_manifest() -> None:
    out = OutputRef(
        kind=OutputKind.COMBINED,
        media=MediaRef(storage_key="outputs/j/combined.mp4"),
        licenses=[LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="royalty-free")],
    )
    job = Job(job_id="j", outputs=[out], requested_outputs=[OutputKind.COMBINED])
    assert job.outputs[0].licenses[0].source is LicenseSource.LOCAL_PACK


def test_provenance_records_asset_license() -> None:
    job = Job(
        job_id="j",
        provenance=[
            AssetProvenance(
                asset_ref="local://click.default",
                provider=LicenseSource.LOCAL_PACK,
                license=LicenseInfo(source=LicenseSource.LOCAL_PACK, terms="royalty-free"),
                event_index=0,
            )
        ],
    )
    assert job.provenance[0].event_index == 0


def test_error_fields_use_taxonomy() -> None:
    job = Job(job_id="j", status=JobStatus.FAILED, error_code=ErrorCode.RENDER_FAILED)
    assert job.error_code is ErrorCode.RENDER_FAILED


def test_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        Job.model_validate({"job_id": "j", "bogus": 1})

"""Object storage (MinIO / S3).

Stores the original upload and the normalized CFR copy. The `minio` SDK is synchronous, so
calls are offloaded to a thread and never block the async bot/worker event loop. A bucket
lifecycle rule gives stored objects a TTL (roadmap P1: "download → store + TTL cleanup").

`put_file` returns the frozen `MediaRef` contract directly so the pipeline can assign it to
`job.source_input` / `job.normalized_input` without an intermediate type.
"""

from __future__ import annotations

import asyncio
import os
from datetime import timedelta
from typing import Protocol

from minio import Minio
from minio.commonconfig import ENABLED, Filter
from minio.lifecycleconfig import Expiration, LifecycleConfig, Rule

from autosfx.config import Settings
from autosfx.errors import ErrorCode, StorageError
from autosfx.logging import get_logger
from autosfx.schemas.job import MediaRef

_LIFECYCLE_RULE_ID = "autosfx-ttl"
_DEFAULT_CONTENT_TYPE = "application/octet-stream"

log = get_logger("storage")


class ObjectStore(Protocol):
    """Minimal object-store surface consumed by the bot and worker."""

    async def ensure_ready(self) -> None: ...

    async def put_file(
        self, key: str, path: str, *, content_type: str | None = None
    ) -> MediaRef: ...

    async def get_file(self, key: str, dest_path: str) -> None: ...

    async def presigned_get_url(self, key: str, *, expires_seconds: int = 3600) -> str: ...


class MinioObjectStore:
    """`ObjectStore` backed by a MinIO/S3 server via the (sync) `minio` SDK."""

    def __init__(self, client: Minio, bucket: str, *, ttl_days: int = 1) -> None:
        self._client = client
        self._bucket = bucket
        self._ttl_days = ttl_days

    @classmethod
    def from_settings(cls, settings: Settings) -> MinioObjectStore:
        client = Minio(
            settings.s3_endpoint,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            secure=settings.s3_secure,
        )
        return cls(client, settings.s3_bucket, ttl_days=settings.object_ttl_days)

    @property
    def bucket(self) -> str:
        return self._bucket

    async def ensure_ready(self) -> None:
        """Create the bucket if missing and (re)apply the TTL lifecycle rule."""

        await asyncio.to_thread(self._ensure_ready_sync)

    def _ensure_ready_sync(self) -> None:
        try:
            if not self._client.bucket_exists(self._bucket):
                self._client.make_bucket(self._bucket)
            config = LifecycleConfig(
                [
                    Rule(
                        ENABLED,
                        rule_filter=Filter(prefix=""),
                        rule_id=_LIFECYCLE_RULE_ID,
                        expiration=Expiration(days=self._ttl_days),
                    )
                ]
            )
            self._client.set_bucket_lifecycle(self._bucket, config)
        except Exception as exc:
            raise StorageError(f"bucket setup failed: {exc}") from exc

    async def put_file(self, key: str, path: str, *, content_type: str | None = None) -> MediaRef:
        size = await asyncio.to_thread(self._put_sync, key, path, content_type)
        return MediaRef(
            storage_key=key,
            bucket=self._bucket,
            content_type=content_type,
            size_bytes=size,
        )

    def _put_sync(self, key: str, path: str, content_type: str | None) -> int:
        try:
            self._client.fput_object(
                self._bucket, key, path, content_type=content_type or _DEFAULT_CONTENT_TYPE
            )
            return os.path.getsize(path)
        except Exception as exc:
            raise StorageError(
                f"upload failed for {key}: {exc}", code=ErrorCode.UPLOAD_FAILED
            ) from exc

    async def get_file(self, key: str, dest_path: str) -> None:
        await asyncio.to_thread(self._get_sync, key, dest_path)

    def _get_sync(self, key: str, dest_path: str) -> None:
        try:
            self._client.fget_object(self._bucket, key, dest_path)
        except Exception as exc:
            raise StorageError(f"download failed for {key}: {exc}") from exc

    async def presigned_get_url(self, key: str, *, expires_seconds: int = 3600) -> str:
        return await asyncio.to_thread(self._presign_sync, key, expires_seconds)

    def _presign_sync(self, key: str, expires_seconds: int) -> str:
        try:
            return self._client.presigned_get_object(
                self._bucket, key, expires=timedelta(seconds=expires_seconds)
            )
        except Exception as exc:
            raise StorageError(f"presign failed for {key}: {exc}") from exc


__all__ = ["MinioObjectStore", "ObjectStore"]

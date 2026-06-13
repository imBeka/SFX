"""GeminiProvider — temporal video captioner for the Foley layer (PF).

Implements `VisionProvider.caption_segment()` over the `google-genai` SDK: the source video is
uploaded once via the Files API (handle cached per path, shared across all of a job's
segments), then each shot is captioned with a clip-window request (`video_metadata`
start/end offset) returning structured JSON. The model is told to report times relative to
the clip; the provider adds the segment offset and clamps into the segment bounds.

`classify()` is implemented minimally (single-frame JSON verdict) to satisfy the interface;
P5 refines the selective-UI path. Network/SDK failures map to `ProviderError` so the Foley
engine can skip a segment without aborting the job.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel, ConfigDict, ValidationError

from autosfx.errors import ErrorCode, ProviderError
from autosfx.interfaces.vision_provider import (
    CaptionEvent,
    FrameWindow,
    VideoSegmentRef,
    VisionProvider,
    VisionResult,
)
from autosfx.logging import get_logger

logger = get_logger(__name__)


class _RawCaption(BaseModel):
    """The captioner's per-item JSON shape (lenient; bad items are dropped, not fatal)."""

    model_config = ConfigDict(extra="ignore")

    tag: str
    start_ms: int
    end_ms: int
    description: str = ""
    confidence: float = 0.5


class _RawClassify(BaseModel):
    model_config = ConfigDict(extra="ignore")

    label: str
    confidence: float = 0.0


def _state_str(state: Any) -> str:
    """Normalize a Files API state (enum or string) to its name."""

    if state is None:
        return ""
    return getattr(state, "name", None) or str(state)


def _seconds(ms: int) -> str:
    """Format milliseconds as a `google-genai` offset string, e.g. 1500 → '1.500s'."""

    return f"{ms / 1000:.3f}s"


class GeminiProvider(VisionProvider):
    """Gemini-backed temporal captioner + single-frame classifier."""

    name = "gemini"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str = "gemini-2.5-flash",
        client: Any | None = None,
        upload_poll_interval: float = 2.0,
        upload_timeout: float = 120.0,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._client = client
        self._upload_poll_interval = upload_poll_interval
        self._upload_timeout = upload_timeout
        self._uploads: dict[str, Any] = {}
        self._upload_lock = asyncio.Lock()

    # ── public API ────────────────────────────────────────────────────────────
    async def caption_segment(self, segment: VideoSegmentRef, prompt: str) -> list[CaptionEvent]:
        uploaded = await self._ensure_uploaded(segment.storage_key)
        video_part = types.Part(
            file_data=types.FileData(file_uri=uploaded.uri, mime_type=uploaded.mime_type),
            video_metadata=types.VideoMetadata(
                start_offset=_seconds(segment.start_ms),
                end_offset=_seconds(segment.end_ms),
            ),
        )
        content = types.Content(role="user", parts=[video_part, types.Part(text=prompt)])
        try:
            response = await self._client_or_raise().aio.models.generate_content(
                model=self._model,
                contents=[content],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=list[_RawCaption],
                ),
            )
        except Exception as exc:
            raise self._map_error(exc) from exc
        raws = self._parse_captions(response)
        return self._to_caption_events(raws, segment)

    async def classify(
        self, frame: str, before_after_window: FrameWindow | None, prompt: str
    ) -> VisionResult:
        data = Path(frame).read_bytes()
        part = types.Part.from_bytes(data=data, mime_type="image/png")
        content = types.Content(role="user", parts=[part, types.Part(text=prompt)])
        try:
            response = await self._client_or_raise().aio.models.generate_content(
                model=self._model,
                contents=[content],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_RawClassify,
                ),
            )
        except Exception as exc:
            raise self._map_error(exc) from exc
        payload = self._loads(response)
        try:
            parsed = _RawClassify.model_validate(payload)
        except ValidationError as exc:
            raise ProviderError(
                f"gemini classify returned malformed JSON: {exc}",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc
        return VisionResult(
            label=parsed.label,
            confidence=min(max(parsed.confidence, 0.0), 1.0),
            raw=payload if isinstance(payload, dict) else None,
        )

    # ── upload handling ───────────────────────────────────────────────────────
    async def _ensure_uploaded(self, storage_key: str) -> Any:
        key = str(Path(storage_key).resolve())
        cached = self._uploads.get(key)
        if cached is not None:
            return cached
        async with self._upload_lock:
            cached = self._uploads.get(key)  # re-check under the lock
            if cached is not None:
                return cached
            client = self._client_or_raise()
            try:
                uploaded = await client.aio.files.upload(file=key)
            except Exception as exc:
                raise self._map_error(exc) from exc
            uploaded = await self._await_active(uploaded)
            self._uploads[key] = uploaded
            return uploaded

    async def _await_active(self, uploaded: Any) -> Any:
        client = self._client_or_raise()
        deadline = time.monotonic() + self._upload_timeout
        while True:
            state = _state_str(getattr(uploaded, "state", None))
            if state == "ACTIVE":
                return uploaded
            if state == "FAILED":
                raise ProviderError(
                    f"gemini file upload failed for {getattr(uploaded, 'name', '?')!r}",
                    code=ErrorCode.PROVIDER_UNAVAILABLE,
                    retryable=False,
                )
            if time.monotonic() >= deadline:
                raise ProviderError(
                    "timed out waiting for gemini file to become ACTIVE",
                    code=ErrorCode.TIMEOUT,
                    retryable=True,
                )
            await asyncio.sleep(self._upload_poll_interval)
            try:
                uploaded = await client.aio.files.get(name=uploaded.name)
            except Exception as exc:
                raise self._map_error(exc) from exc

    # ── parsing ───────────────────────────────────────────────────────────────
    def _parse_captions(self, response: Any) -> list[_RawCaption]:
        parsed = getattr(response, "parsed", None)
        items: Any = parsed if parsed is not None else self._loads(response)
        items = _as_list(items)
        out: list[_RawCaption] = []
        for item in items:
            try:
                out.append(
                    item if isinstance(item, _RawCaption) else _RawCaption.model_validate(item)
                )
            except ValidationError:
                logger.warning("gemini_caption_item_dropped", item=str(item)[:200])
        return out

    def _loads(self, response: Any) -> Any:
        text = getattr(response, "text", None)
        if not text:
            raise ProviderError(
                "gemini returned an empty response",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            )
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"gemini returned non-JSON output: {exc}",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc

    def _to_caption_events(
        self, raws: list[_RawCaption], segment: VideoSegmentRef
    ) -> list[CaptionEvent]:
        events: list[CaptionEvent] = []
        lo, hi = segment.start_ms, segment.end_ms
        for raw in raws:
            start = _clamp(lo + max(0, raw.start_ms), lo, hi)
            end = _clamp(lo + max(0, raw.end_ms), lo, hi)
            if end <= start:
                continue
            events.append(
                CaptionEvent(
                    taxonomy_tag=raw.tag,
                    start_ms=start,
                    end_ms=end,
                    description=raw.description,
                    confidence=min(max(raw.confidence, 0.0), 1.0),
                )
            )
        return events

    # ── helpers ───────────────────────────────────────────────────────────────
    def _client_or_raise(self) -> Any:
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise ProviderError(
                "Gemini API key is not configured",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=False,
            )
        self._client = genai.Client(api_key=self._api_key)
        return self._client

    def _map_error(self, exc: Exception) -> ProviderError:
        if isinstance(exc, ProviderError):
            return exc
        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            if code == 429:
                return ProviderError(str(exc), code=ErrorCode.PROVIDER_QUOTA, retryable=True)
            if isinstance(code, int) and 500 <= code < 600:
                return ProviderError(str(exc), code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=True)
            return ProviderError(str(exc), code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=False)
        if isinstance(exc, TimeoutError):
            return ProviderError(str(exc), code=ErrorCode.TIMEOUT, retryable=True)
        return ProviderError(str(exc), code=ErrorCode.PROVIDER_UNAVAILABLE, retryable=True)


def _clamp(value: int, low: int, high: int) -> int:
    return min(max(value, low), high)


def _as_list(items: Any) -> list[Any]:
    """Accept a bare JSON list or a single-key wrapper object like {"captions": [...]}."""

    if isinstance(items, list):
        return items
    if isinstance(items, dict):
        for value in items.values():
            if isinstance(value, list):
                return value
    return []


__all__ = ["GeminiProvider"]

"""GeminiProvider — caption parsing, upload caching, and error mapping (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from autosfx.errors import ErrorCode, ProviderError
from autosfx.interfaces.vision_provider import VideoSegmentRef
from autosfx.providers.gemini import GeminiProvider


class _FakeFile:
    def __init__(
        self,
        name: str = "files/abc",
        uri: str = "https://files/abc",
        mime_type: str = "video/mp4",
        state: str = "ACTIVE",
    ) -> None:
        self.name = name
        self.uri = uri
        self.mime_type = mime_type
        self.state = state


class _FakeFiles:
    def __init__(self, upload_file: _FakeFile, get_states: list[str]) -> None:
        self._upload_file = upload_file
        self._get_states = list(get_states)
        self.upload_calls = 0
        self.get_calls = 0

    async def upload(self, *, file: str) -> _FakeFile:
        self.upload_calls += 1
        return self._upload_file

    async def get(self, *, name: str) -> _FakeFile:
        self.get_calls += 1
        state = self._get_states.pop(0) if self._get_states else "ACTIVE"
        return _FakeFile(
            name=name, uri=self._upload_file.uri, mime_type=self._upload_file.mime_type, state=state
        )


class _FakeModels:
    def __init__(self, responses: list) -> None:
        self._responses = list(responses)
        self.calls: list[SimpleNamespace] = []

    async def generate_content(self, *, model, contents, config):
        self.calls.append(SimpleNamespace(model=model, contents=contents, config=config))
        item = (
            self._responses.pop(0) if self._responses else SimpleNamespace(parsed=None, text="[]")
        )
        if isinstance(item, Exception):
            raise item
        return item


class _FakeClient:
    def __init__(self, *, upload_file=None, get_states=(), responses=()) -> None:
        self.files = _FakeFiles(upload_file or _FakeFile(), list(get_states))
        self.models = _FakeModels(list(responses))
        self.aio = SimpleNamespace(files=self.files, models=self.models)


def _resp(*, parsed=None, text=None) -> SimpleNamespace:
    return SimpleNamespace(parsed=parsed, text=text)


def _segment(start: int = 1000, end: int = 4000) -> VideoSegmentRef:
    return VideoSegmentRef(storage_key="/tmp/video.mp4", start_ms=start, end_ms=end)


async def test_captions_offset_into_segment_and_clamp() -> None:
    parsed = [
        {
            "tag": "water_pour",
            "start_ms": 500,
            "end_ms": 2000,
            "description": "pour",
            "confidence": 0.9,
        },
        {"tag": "impact", "start_ms": 0, "end_ms": 5000, "description": "hit", "confidence": 0.8},
        {"tag": "fizz", "start_ms": 5000, "end_ms": 5500, "description": "drop", "confidence": 0.7},
    ]
    client = _FakeClient(responses=[_resp(parsed=parsed)])
    provider = GeminiProvider(client=client)

    captions = await provider.caption_segment(_segment(1000, 4000), "prompt")

    # First: clip-relative 500..2000 → absolute 1500..3000.
    assert (captions[0].taxonomy_tag, captions[0].start_ms, captions[0].end_ms) == (
        "water_pour",
        1500,
        3000,
    )
    # Second: 0..5000 → 1000..6000, end clamped to the segment end (4000).
    assert (captions[1].start_ms, captions[1].end_ms) == (1000, 4000)
    # Third: lands entirely past the segment end → dropped (empty after clamp).
    assert len(captions) == 2


async def test_request_carries_clip_offsets() -> None:
    client = _FakeClient(responses=[_resp(parsed=[])])
    provider = GeminiProvider(client=client)
    await provider.caption_segment(_segment(1000, 4000), "prompt")

    video_part = client.models.calls[0].contents[0].parts[0]
    assert video_part.video_metadata.start_offset == "1.000s"
    assert video_part.video_metadata.end_offset == "4.000s"


async def test_confidence_clamped_to_unit_interval() -> None:
    parsed = [
        {"tag": "impact", "start_ms": 0, "end_ms": 1000, "description": "", "confidence": 1.7}
    ]
    provider = GeminiProvider(client=_FakeClient(responses=[_resp(parsed=parsed)]))
    captions = await provider.caption_segment(_segment(0, 2000), "p")
    assert captions[0].confidence == 1.0


async def test_malformed_item_dropped_via_json_path() -> None:
    text = json.dumps(
        [
            {"tag": "impact", "start_ms": 0, "end_ms": 1000, "confidence": 0.9},
            {"oops": True},
        ]
    )
    provider = GeminiProvider(client=_FakeClient(responses=[_resp(text=text)]))
    captions = await provider.caption_segment(_segment(0, 2000), "p")
    assert len(captions) == 1
    assert captions[0].taxonomy_tag == "impact"


async def test_unparseable_json_raises_provider_error() -> None:
    provider = GeminiProvider(client=_FakeClient(responses=[_resp(text="not json")]))
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.retryable is True


async def test_two_segments_share_one_upload() -> None:
    client = _FakeClient(responses=[_resp(parsed=[]), _resp(parsed=[])])
    provider = GeminiProvider(client=client)
    await provider.caption_segment(_segment(0, 1000), "p")
    await provider.caption_segment(_segment(1000, 2000), "p")
    assert client.files.upload_calls == 1


async def test_upload_polls_until_active() -> None:
    client = _FakeClient(
        upload_file=_FakeFile(state="PROCESSING"),
        get_states=["PROCESSING", "ACTIVE"],
        responses=[_resp(parsed=[])],
    )
    provider = GeminiProvider(client=client, upload_poll_interval=0.0)
    await provider.caption_segment(_segment(), "p")
    assert client.files.get_calls == 2


async def test_failed_upload_raises_non_retryable() -> None:
    client = _FakeClient(upload_file=_FakeFile(state="FAILED"))
    provider = GeminiProvider(client=client, upload_poll_interval=0.0)
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.retryable is False


async def test_upload_timeout_raises_timeout() -> None:
    client = _FakeClient(
        upload_file=_FakeFile(state="PROCESSING"), get_states=["PROCESSING", "PROCESSING"]
    )
    provider = GeminiProvider(client=client, upload_poll_interval=0.0, upload_timeout=-1.0)
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.code is ErrorCode.TIMEOUT


async def test_api_error_429_maps_to_quota() -> None:
    err = genai_errors.APIError(429, {})
    provider = GeminiProvider(client=_FakeClient(responses=[err]))
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.code is ErrorCode.PROVIDER_QUOTA
    assert exc.value.retryable is True


async def test_api_error_500_is_retryable_unavailable() -> None:
    err = genai_errors.APIError(503, {})
    provider = GeminiProvider(client=_FakeClient(responses=[err]))
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.code is ErrorCode.PROVIDER_UNAVAILABLE
    assert exc.value.retryable is True


async def test_no_key_and_no_client_raises_non_retryable() -> None:
    provider = GeminiProvider()  # no api_key, no injected client
    with pytest.raises(ProviderError) as exc:
        await provider.caption_segment(_segment(), "p")
    assert exc.value.retryable is False


async def test_classify_minimal_happy_path(tmp_path: Path) -> None:
    frame = tmp_path / "frame.png"
    frame.write_bytes(b"\x89PNG\r\n")
    text = json.dumps({"label": "button", "confidence": 0.92})
    provider = GeminiProvider(client=_FakeClient(responses=[_resp(text=text)]))
    result = await provider.classify(str(frame), None, "what is this?")
    assert result.label == "button"
    assert result.confidence == pytest.approx(0.92)

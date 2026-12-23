"""ElevenLabsProvider — generated diegetic cues for GENERATE rules (PF).

Implements `SFXProvider.resolve()` for `resolution_mode=GENERATE` rules via the ElevenLabs
Text-to-SFX REST API (the productionized form of `scripts/build_sfx_pack.py`). The cue prompt
is the event's caption (or a taxonomy default) and the generated length is matched to the
event interval, so a 3 s pour yields a ~3 s sound — no looping needed.

Every generated cue is cached on disk keyed by a hash of (prompt, duration, output format) so
repeated jobs never re-bill. The HTTP transport is injectable for hermetic tests
(`httpx.MockTransport`); the provider never needs a key or the network under unit test.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import httpx

from autosfx.errors import ErrorCode, ProviderError
from autosfx.foley import taxonomy
from autosfx.interfaces.sfx_provider import AudioRef, SFXProvider, SfxResolutionResult
from autosfx.schemas.event import Event
from autosfx.schemas.license import LicenseInfo, LicenseSource
from autosfx.schemas.mapping import MappingProfile, ResolutionMode
from autosfx.sfx import resolution as res

API_PATH = "/v1/sound-generation"
OUTPUT_FORMAT = "mp3_44100_128"
SAMPLE_RATE = 44100
PROMPT_INFLUENCE = 0.3  # matches scripts/build_sfx_pack.py
MIN_DURATION_S = 0.5
MAX_DURATION_S = 22.0  # ElevenLabs Text-to-SFX upper bound
DEFAULT_POINT_DURATION_S = 1.0

_LICENSE = LicenseInfo(
    source=LicenseSource.ELEVENLABS,
    terms="royalty-free (ElevenLabs commercial license)",
    source_url="https://elevenlabs.io/terms-of-use",
)


class ElevenLabsProvider(SFXProvider):
    """SFXProvider that generates duration-matched cues via ElevenLabs Text-to-SFX."""

    name = "elevenlabs"

    def __init__(
        self,
        api_key: str | None,
        *,
        cache_dir: str | Path,
        base_url: str = "https://api.elevenlabs.io",
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 120.0,
    ) -> None:
        self._api_key = api_key
        self._cache_dir = Path(cache_dir)
        self._base_url = base_url
        self._transport = transport
        self._timeout = timeout
        self._http: httpx.AsyncClient | None = None

    async def resolve(self, event: Event, profile: MappingProfile) -> SfxResolutionResult:
        rule = res.find_rule(event, profile)
        if rule is None or rule.resolution_mode is not ResolutionMode.GENERATE:
            raise ProviderError(
                f"elevenlabs only serves GENERATE rules; got "
                f"{rule.resolution_mode.value if rule else None!r} for "
                f"event_type={event.event_type.value!r} taxonomy_tag={event.taxonomy_tag!r}",
                code=ErrorCode.SFX_RESOLUTION_FAILED,
                retryable=False,
            )
        if not self._api_key:
            raise ProviderError(
                "ElevenLabs API key is not configured",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=False,
            )

        prompt = (event.description or "").strip() or taxonomy.prompt_for(
            event.taxonomy_tag or "foley"
        )
        duration_s = self._duration_seconds(event)
        digest = _cache_key(prompt, duration_s)
        path = self._cache_dir / f"{digest}.mp3"

        if not (path.is_file() and path.stat().st_size > 0):
            audio = await self._generate(prompt, duration_s)
            self._write_cache(path, audio)

        return SfxResolutionResult(
            audio_ref=self._build_audio_ref(event, path, duration_s),
            license=_LICENSE,
            sound_id=f"elevenlabs.{event.taxonomy_tag or 'foley'}.{digest[:8]}",
            category=rule.sfx_category,
        )

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    # ── internals ─────────────────────────────────────────────────────────────
    def _duration_seconds(self, event: Event) -> float:
        if event.end_pts_ms is not None:
            seconds = (event.end_pts_ms - event.pts_ms) / 1000
        else:
            seconds = DEFAULT_POINT_DURATION_S
        seconds = min(max(seconds, MIN_DURATION_S), MAX_DURATION_S)
        return round(seconds, 1)

    async def _generate(self, prompt: str, duration_s: float) -> bytes:
        body = {
            "text": prompt,
            "duration_seconds": duration_s,
            "prompt_influence": PROMPT_INFLUENCE,
        }
        try:
            response = await self._client().post(
                API_PATH,
                params={"output_format": OUTPUT_FORMAT},
                headers={"xi-api-key": self._api_key or ""},
                json=body,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError(
                f"elevenlabs request timed out: {exc}",
                code=ErrorCode.TIMEOUT,
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"elevenlabs request failed: {exc}",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            ) from exc
        self._raise_for_status(response)
        return response.content

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        detail = response.text[:300]
        if status == 429:
            raise ProviderError(
                f"elevenlabs quota exceeded (429): {detail}",
                code=ErrorCode.PROVIDER_QUOTA,
                retryable=True,
            )
        if status in (401, 403, 422):
            raise ProviderError(
                f"elevenlabs rejected the request ({status}): {detail}",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=False,
            )
        if 500 <= status < 600:
            raise ProviderError(
                f"elevenlabs server error ({status}): {detail}",
                code=ErrorCode.PROVIDER_UNAVAILABLE,
                retryable=True,
            )
        raise ProviderError(
            f"elevenlabs request failed ({status}): {detail}",
            code=ErrorCode.PROVIDER_UNAVAILABLE,
            retryable=False,
        )

    def _write_cache(self, path: Path, audio: bytes) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(audio)
        os.replace(tmp, path)  # atomic: no partial cache entries on crash

    def _build_audio_ref(self, event: Event, path: Path, duration_s: float) -> AudioRef:
        target_duration_ms, duck = res.cue_hints(event)
        is_interval = event.end_pts_ms is not None
        return AudioRef(
            ref=str(path),
            duration_ms=round(duration_s * 1000),
            sample_rate=SAMPLE_RATE,
            content_type="audio/mpeg",
            target_duration_ms=target_duration_ms,
            loop=False,  # the cue is generated at the target length — no looping
            duck=duck,
            gain_db=None,
            fade_in_ms=res.DEFAULT_FADE_IN_MS if is_interval else None,
            fade_out_ms=res.DEFAULT_FADE_OUT_MS if is_interval else None,
        )

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=self._timeout,
                transport=self._transport,
            )
        return self._http


def _cache_key(prompt: str, duration_s: float) -> str:
    payload = json.dumps(
        {
            "text": prompt,
            "duration_seconds": duration_s,
            "prompt_influence": PROMPT_INFLUENCE,
            "format": OUTPUT_FORMAT,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


__all__ = ["ElevenLabsProvider"]

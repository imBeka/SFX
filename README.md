# Auto-SFX Telegram Bot

Send a video to a Telegram bot; the system detects on-screen events (scene transitions,
text appearing, UI interactions, and — when a cursor is visible — clicks), maps each to a
sound effect, overlays them at frame-accurate timestamps with FFmpeg, and returns a
re-mixed video.

This repository is built in phases (see [`implementation-roadmap.md`](implementation-roadmap.md)).
**Phase 0 (Foundations & Frozen Contracts)** and **Phase 1 (Transport & Media Backbone)** are
complete. Phase 1 implements the full async loop **minus detection/render**: a video sent to the
bot is validated, downloaded, stored, probed, normalized to CFR, run through a stub worker job with
live progress, and a placeholder result (the normalized CFR video) is returned.

There is **no real detection or rendering yet** (Phases 2 and 3); the detection/render stages are
stubs that emit progress.

## Requirements

- [uv](https://docs.astral.sh/uv/) (installs/manages Python 3.12 automatically)
- Docker + Docker Compose (Redis / MinIO / Telegram Bot API + the bot & worker services)
- No local FFmpeg needed — the worker image ships ffmpeg, and host-dev probing runs ffmpeg via a
  container (`AUTOSFX_FFMPEG_MODE=docker`).

## Quickstart

```bash
# 1. Install dependencies into a 3.12 virtualenv (uv downloads 3.12 if missing)
uv sync

# 2. Lint, format-check, and run the test suite (unit tests need no Docker/Telegram)
uv run ruff check .
uv run ruff format --check .
uv run pytest -m "not integration"

# 3. (Optional) run the integration tests (real ffprobe/ffmpeg over the fixtures;
#    auto-skips when ffmpeg/Docker or the fixture media is unavailable)
./fixtures/generate_fixtures.sh   # generate fixture media first (uses containerized ffmpeg)
uv run pytest -m integration

# 4. (Optional) regenerate exported JSON Schema from the pydantic models
uv run python -m autosfx.schemas.export
```

## Running the bot (Phase 1 live end-to-end)

```bash
cp .env.example .env
# Fill in: TELEGRAM_API_ID / TELEGRAM_API_HASH (https://my.telegram.org) and
#          AUTOSFX_BOT_TOKEN (from @BotFather).

docker compose up -d --build        # redis, minio, telegram-bot-api, bot, worker
docker compose logs -f bot worker   # watch ingestion + processing
```

Then, in Telegram, send your bot a video (≤2 min, ≤1080p). You should see it move through
`queued → downloading → normalizing → … → delivering`, then receive the normalized CFR video back
as the Phase 1 placeholder. Send an oversized or non-video file to get a friendly rejection.

**Worker-restart recovery:** kill the worker mid-job (`docker compose restart worker`); the job is
recovered from the processing list on startup and runs to completion (retry/dead-letter).

> The **Telegram Bot API**, **bot**, and **worker** containers need real `TELEGRAM_API_ID` /
> `TELEGRAM_API_HASH` and `AUTOSFX_BOT_TOKEN` to start. Redis and MinIO start without secrets. CI
> starts none of these containers — it runs lint + schema/contract + unit tests only.

## Layout

```
src/autosfx/
  config.py        # pydantic-settings Settings (env-driven, AUTOSFX_ prefix)
  logging.py       # structlog structured-logging setup
  metrics.py       # metrics hook interface + no-op sink
  errors.py        # error taxonomy (exception hierarchy + stable error codes)
  progress.py      # throttled Telegram progress reporter            (P1)
  schemas/         # Event, Job, Mapping, License pydantic models + JSON Schema export
  interfaces/      # SFXProvider / VisionProvider ABCs + stub implementations
  jsonschema/      # exported JSON Schema (.json), regenerated from the models
  storage/         # MinIO object store (put/get/presign + TTL lifecycle)  (P1)
  media/           # ffmpeg/ffprobe runner, probe (fps/VFR/res), normalize→CFR  (P1)
  queue/           # Redis reliable queue, job-state store, per-user rate limiter  (P1)
  bot/             # aiogram gateway: validation, ingest service, handlers, app   (P1)
  worker/          # job pipeline, reliability loop (retry/DLQ/recover), transport (P1)
fixtures/          # synthetic CFR/VFR media generator + golden event files
tests/             # contract + Phase-1 unit tests; tests/integration/ (ffmpeg, auto-skip)
docker-compose.yml # Redis + MinIO + Telegram Bot API + bot + worker
Dockerfile         # shared bot/worker image (python:3.12 + ffmpeg)        (P1)
```

## Phase 1 components

| Component | Module | Role |
|---|---|---|
| **Bot gateway** | `autosfx.bot` | Validate type/size/duration, rate-limit per user, enqueue, ack. |
| **Object store** | `autosfx.storage` | Store original + normalized media in MinIO with a TTL lifecycle. |
| **Media** | `autosfx.media` | `ffprobe` (fps/VFR/res/duration) + `ffmpeg` normalize→CFR (re-verified). |
| **Queue** | `autosfx.queue` | Reliable Redis queue, job-state persistence, per-user rate limiting. |
| **Worker** | `autosfx.worker` | Run the job pipeline with concurrency cap, retry/dead-letter, crash recovery. |

## The frozen contracts (Phase 0)

| Contract | Module | Purpose |
|---|---|---|
| **Event schema** | `autosfx.schemas.event` | The system linchpin — every detector emits it, render & VLM read it. |
| **SFX provider interface** | `autosfx.interfaces.sfx_provider` | `resolve(event, profile) -> AudioRef + license`. |
| **Vision provider interface** | `autosfx.interfaces.vision_provider` | `classify(frame, window, prompt) -> label + confidence`. |
| **Mapping config** | `autosfx.schemas.mapping` | Versioned, profile-keyed `(event_type, modifiers) -> sfx`. |
| **Job / state model** | `autosfx.schemas.job` | Status enum + provenance + per-output license list + error fields. |

Per the roadmap's single-writer rule, **only Phase 0 edits these contracts**; later phases
consume them and escalate (rather than unilaterally make) any required change.

# Auto-SFX Telegram Bot

Send a video to a Telegram bot; the system detects on-screen events (scene transitions,
text appearing, UI interactions, and — when a cursor is visible — clicks), maps each to a
sound effect, overlays them at frame-accurate timestamps with FFmpeg, and returns a
re-mixed video.

This repository is built in phases (see [`implementation-roadmap.md`](implementation-roadmap.md)).
**You are looking at Phase 0 — Foundations & Frozen Contracts:** a reproducible dev
environment plus the typed, test-backed contracts (Event schema, provider interfaces,
mapping config, job/state model) that every later workstream builds against in parallel.

There is **no detection, rendering, or real provider logic yet** — only the scaffold,
the frozen contracts, and fixtures.

## Requirements

- [uv](https://docs.astral.sh/uv/) (installs/manages Python 3.12 automatically)
- Docker + Docker Compose (for the Redis / MinIO / Telegram Bot API dev environment)
- No local FFmpeg needed — fixtures are generated via a containerized ffmpeg.

## Quickstart

```bash
# 1. Install dependencies into a 3.12 virtualenv (uv downloads 3.12 if missing)
uv sync

# 2. Lint, format-check, and run the contract tests
uv run ruff check .
uv run ruff format --check .
uv run pytest

# 3. Bring up the dev environment (Redis + MinIO + self-hosted Telegram Bot API)
cp .env.example .env        # then fill in TELEGRAM_API_ID / TELEGRAM_API_HASH
docker compose up -d

# 4. (Optional) regenerate fixture media with containerized ffmpeg
./fixtures/generate_fixtures.sh

# 5. (Optional) regenerate exported JSON Schema from the pydantic models
uv run python -m autosfx.schemas.export
```

> The **Telegram Bot API** container needs real `TELEGRAM_API_ID` / `TELEGRAM_API_HASH`
> values (from <https://my.telegram.org>) to start. Redis and MinIO start without any
> secrets. CI does not start the Bot API container — it only runs lint + schema/contract tests.

## Layout

```
src/autosfx/
  config.py        # pydantic-settings Settings (env-driven, AUTOSFX_ prefix)
  logging.py       # structlog structured-logging setup
  metrics.py       # metrics hook interface + no-op sink
  errors.py        # error taxonomy (exception hierarchy + stable error codes)
  schemas/         # Event, Job, Mapping, License pydantic models + JSON Schema export
  interfaces/      # SFXProvider / VisionProvider ABCs + stub implementations
  jsonschema/      # exported JSON Schema (.json), regenerated from the models
fixtures/          # synthetic CFR/VFR media generator + golden event files
tests/             # contract tests (schemas validate/reject, interfaces import, golden files)
docker-compose.yml # Redis + MinIO + self-hosted Telegram Bot API server
```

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

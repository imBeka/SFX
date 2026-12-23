# Auto-SFX

A Telegram bot that adds sound effects to videos. Send it a clip, and it finds scene changes, text appearing and mouse clicks, places a sound on each one, and sends the video back.

It works without any AI services, using a bundled sound pack. With API keys, it can also describe what happens in the video (footsteps, a door closing) and generate sounds to match.

## How it works

1. **Download:** the bot checks the file (up to 2 minutes, 1080p and 200 MB by default) and queues a job in Redis.
2. **Normalize:** FFmpeg converts the video to a constant frame rate, so detected times line up with frames.
3. **Detect:** OpenCV finds cuts, fades, text and clicks. Clicks are only detected when a mouse cursor is visible.
4. **Describe (optional):** Gemini lists physical sounds in each shot, and their timing is matched to motion in the video.
5. **Mix:** each event gets a sound from the pack or from ElevenLabs, and FFmpeg renders the result.
6. **Deliver:** the bot sends the video back. The full audio mix and a separate effects track are saved to object storage.

Failed jobs are retried, then moved to a dead-letter queue. Jobs interrupted by a worker restart are picked up again.

## Run it

You need Docker, a bot token from [@BotFather](https://t.me/BotFather), and an API ID and hash from [my.telegram.org](https://my.telegram.org).

```bash
cp .env.example .env    # fill in TELEGRAM_API_ID, TELEGRAM_API_HASH and AUTOSFX_BOT_TOKEN
docker compose up -d --build
docker compose logs -f bot worker
```

Then send your bot a video.

Optional keys in `.env`:

| Variable | Adds |
|---|---|
| `AUTOSFX_GEMINI_API_KEY` | Detection of physical sounds in the video |
| `AUTOSFX_ELEVENLABS_API_KEY` | Generated sounds to match them |

## Development

You need [uv](https://docs.astral.sh/uv/), which installs Python 3.12 if it is missing.

```bash
uv sync
uv run ruff check .
uv run pytest -m "not integration"   # no Docker or API keys needed
uv run pytest -m integration         # needs FFmpeg or Docker; AI tests are skipped without keys
```

The detection tests compare results against short generated clips in `fixtures/media`. To recreate them, run `./fixtures/generate_fixtures.sh`.

## Code layout

| Folder in `src/autosfx` | What it does |
|---|---|
| `bot` | Telegram handlers, file checks and rate limits |
| `queue`, `storage` | Redis job queue and state, S3-compatible storage |
| `worker` | Runs each job through the steps above |
| `media` | FFmpeg and ffprobe |
| `detect` | Cuts, fades, text and clicks |
| `foley`, `providers` | AI descriptions and generated sounds |
| `sfx`, `render` | Choosing sounds and mixing them |
| `schemas`, `interfaces` | Shared data models and provider interfaces |

## Status

The full flow works, from upload to finished video. Typing, pop-up and notification sounds are defined but not detected yet.

The design notes are in [implementation-roadmap.md](implementation-roadmap.md).

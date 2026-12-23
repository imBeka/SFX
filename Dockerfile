# syntax=docker/dockerfile:1
# Shared image for the `bot` and `worker` services (they differ only by command).
# ffmpeg/ffprobe are baked in so the worker runs with AUTOSFX_FFMPEG_MODE=local in-container.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# uv (copied from the official distroless image) for reproducible, locked installs.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

# Install dependencies first (cached), then the project itself, from the frozen lockfile.
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# Default command; the compose `bot` service overrides it.
CMD ["python", "-m", "autosfx.worker"]

#!/usr/bin/env bash
# Generate synthetic fixture media using a *containerized* ffmpeg — no local ffmpeg needed.
# These clips are the inputs the P2 detector is tested against; the matching ground-truth
# event lists live in fixtures/golden/*.events.json.
#
# Usage:  ./fixtures/generate_fixtures.sh
set -euo pipefail

FFMPEG_IMAGE="${FFMPEG_IMAGE:-jrottenberg/ffmpeg:6.1-alpine}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MEDIA_DIR="${SCRIPT_DIR}/media"
mkdir -p "${MEDIA_DIR}"

if ! command -v docker >/dev/null 2>&1; then
  echo "error: docker is required (used to run ffmpeg without a local install)." >&2
  exit 1
fi

ff() {
  # Run ffmpeg in a throwaway container with the media dir mounted at /out.
  docker run --rm -v "${MEDIA_DIR}:/out" "${FFMPEG_IMAGE}" -hide_banner -y "$@"
}

echo "==> cfr_30fps.mp4 — constant 30 fps, hard cuts at 3s/6s/9s"
ff -f lavfi -i "color=c=red:s=640x360:d=3:r=30" \
   -f lavfi -i "color=c=green:s=640x360:d=3:r=30" \
   -f lavfi -i "color=c=blue:s=640x360:d=3:r=30" \
   -f lavfi -i "color=c=yellow:s=640x360:d=3:r=30" \
   -filter_complex "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0,format=yuv420p[v]" \
   -map "[v]" -r 30 -fps_mode cfr /out/cfr_30fps.mp4

echo "==> vfr_sample.mp4 — mixed input rates muxed as VFR (true PTS != frame/fps)"
ff -f lavfi -i "color=c=red:s=320x240:d=2:r=15" \
   -f lavfi -i "color=c=blue:s=320x240:d=2:r=30" \
   -filter_complex "[0:v][1:v]concat=n=2:v=1:a=0,format=yuv420p[v]" \
   -map "[v]" -fps_mode vfr /out/vfr_sample.mp4

echo "==> cursor.mp4 — moving white 'cursor' sprite over a gray scene (cursor present)"
ff -f lavfi -i "color=c=gray:s=640x360:d=5:r=30" \
   -f lavfi -i "color=c=white:s=12x18:d=5:r=30" \
   -filter_complex "[0:v][1:v]overlay=x=120+t*30:y=90+t*22,format=yuv420p[v]" \
   -map "[v]" -r 30 -fps_mode cfr /out/cursor.mp4

echo "==> no_cursor.mp4 — general video, one fade transition, NO cursor (graceful degradation)"
ff -f lavfi -i "color=c=black:s=640x360:d=5:r=30" \
   -filter_complex "fade=t=in:st=2.0:d=1.0,format=yuv420p[v]" \
   -map "[v]" -r 30 -fps_mode cfr /out/no_cursor.mp4

echo "Done. Wrote fixtures to ${MEDIA_DIR}:"
ls -1 "${MEDIA_DIR}"

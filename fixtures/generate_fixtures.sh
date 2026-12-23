#!/usr/bin/env bash
# Generate synthetic fixture media using a *containerized* ffmpeg — no local ffmpeg needed.
# These clips are the inputs the P2 detector is tested against; the matching ground-truth
# event lists live in fixtures/golden/*.events.json.
#
# Every golden event corresponds to a *physically visible* change in the clip (P2 requirement:
# ground truth must be detectable). After regenerating, verify PTS values with
# `ffprobe -show_frames` and keep the golden files in sync.
#
# Usage:  ./fixtures/generate_fixtures.sh
set -euo pipefail

FFMPEG_IMAGE="${FFMPEG_IMAGE:-jrottenberg/ffmpeg:6.1-alpine}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MEDIA_DIR="${SCRIPT_DIR}/media"
SPRITE_SRC="${SCRIPT_DIR}/../src/autosfx/detect/assets/cursor_arrow.png"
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
# red 2s@15fps (frames 0-29) | blue 1.5s@30fps (frames 30-74) | green 2s@24fps (frames 75-122)
# => real cuts at frame 30 (~2000 ms) and frame 75 (~3500 ms).
ff -f lavfi -i "color=c=red:s=320x240:d=2:r=15" \
   -f lavfi -i "color=c=blue:s=320x240:d=1.5:r=30" \
   -f lavfi -i "color=c=green:s=320x240:d=2:r=24" \
   -filter_complex "[0:v][1:v][2:v]concat=n=3:v=1:a=0,format=yuv420p[v]" \
   -map "[v]" -fps_mode vfr /out/vfr_sample.mp4

echo "==> cursor.mp4 — arrow cursor over gray: 2 click flashes + 1 text block (cursor present)"
# Cursor path (tip): (60,60) -> (150,112) over 0-1s; hold to 1.8s; -> (260,200) over 1.8-3s;
# hold to 6s. Click feedback = small yellow flash under the cursor at t=1.0-1.2 and t=4.0-4.2.
# "Text" = two white bars (frame-diff text detector target, no OCR in P2) appearing at t=2.0.
cp "${SPRITE_SRC}" "${MEDIA_DIR}/cursor_sprite.png"
ff -f lavfi -i "color=c=gray:s=640x360:d=6:r=30" \
   -framerate 30 -loop 1 -i /out/cursor_sprite.png \
   -filter_complex "\
[0:v]drawbox=enable='between(t,1.0,1.2)':x=145:y=110:w=30:h=16:color=yellow:t=fill,\
drawbox=enable='between(t,4.0,4.2)':x=255:y=198:w=30:h=16:color=yellow:t=fill,\
drawbox=enable='gte(t,2.0)':x=380:y=80:w=140:h=12:color=white:t=fill,\
drawbox=enable='gte(t,2.0)':x=380:y=100:w=100:h=12:color=white:t=fill[bg];\
[bg][1:v]overlay=\
x='if(lt(t,1),60+90*t,if(lt(t,1.8),150,if(lt(t,3),150+110*(t-1.8)/1.2,260)))':\
y='if(lt(t,1),60+52*t,if(lt(t,1.8),112,if(lt(t,3),112+88*(t-1.8)/1.2,200)))',\
format=yuv420p[v]" \
   -map "[v]" -r 30 -fps_mode cfr -t 6 /out/cursor.mp4
rm -f "${MEDIA_DIR}/cursor_sprite.png"

echo "==> no_cursor.mp4 — general video, one real fade-to-black, NO cursor"
# purple 0-2s, fade-out 2-3s (frames 60-90), black 3-5s.
ff -f lavfi -i "color=c=purple:s=640x360:d=5:r=30" \
   -filter_complex "fade=t=out:st=2.0:d=1.0,format=yuv420p[v]" \
   -map "[v]" -r 30 -fps_mode cfr /out/no_cursor.mp4

echo "Done. Wrote fixtures to ${MEDIA_DIR}:"
ls -1 "${MEDIA_DIR}"

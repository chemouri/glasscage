#!/usr/bin/env bash
# Record a 45-second virtual desktop demo (MP4 + <=5 MB GIF) from the running
# Glasscage devcontainer display (:99) using the container's ffmpeg/x11grab.
# Intended for manual maintainer demo capture; never runs automatically in CI.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-$REPO_ROOT/docs/demo}"
DURATION="${DEMO_SECONDS:-45}"
FPS="${DEMO_FPS:-12}"
WIDTH="${DEMO_GIF_WIDTH:-1100}"
DISPLAY_NUM="${DEMO_DISPLAY:-:99}"

source "$REPO_ROOT/scripts/_container.sh"

CID="$(find_container "$REPO_ROOT" || true)"
if [[ -z "$CID" ]]; then
  echo "Error: no running Glasscage devcontainer found. Run 'gcage up' first." >&2
  exit 1
fi

mkdir -p "$OUT_DIR"
MP4_OUT="$OUT_DIR/desktop-demo.mp4"
GIF_OUT="$OUT_DIR/desktop-demo.gif"
CONTAINER_MP4="/tmp/gcage-demo-$$.mp4"

cleanup() {
  docker exec "$CID" rm -f "$CONTAINER_MP4" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[demo] Recording ${DURATION}s of display ${DISPLAY_NUM} inside container ${CID}..."
docker exec -u vscode "$CID" bash -lc '
  set -euo pipefail
  command -v ffmpeg >/dev/null 2>&1 || { echo "ffmpeg missing inside container" >&2; exit 1; }
  size="$(DISPLAY="'"$DISPLAY_NUM"'" xdpyinfo 2>/dev/null | awk "/dimensions:/ {print \$2; exit}")"
  size="${size:-1280x800}"
  ffmpeg -y -f x11grab -video_size "$size" -framerate "'"$FPS"'" -i "'"$DISPLAY_NUM"'.0" \
    -t "'"$DURATION"'" -pix_fmt yuv420p -c:v libx264 -preset veryfast -crf 23 "'"$CONTAINER_MP4"'"
'

docker cp "$CID:$CONTAINER_MP4" "$MP4_OUT"
echo "[demo] Saved MP4 -> $MP4_OUT ($(du -h "$MP4_OUT" | awk '{print $1}'))"

if command -v ffmpeg >/dev/null 2>&1; then
  palette="$(mktemp --suffix=.png)"
  ffmpeg -y -i "$MP4_OUT" \
    -vf "fps=${FPS},scale=${WIDTH}:-1:flags=lanczos,palettegen=stats_mode=diff" \
    "$palette" >/dev/null 2>&1
  ffmpeg -y -i "$MP4_OUT" -i "$palette" \
    -lavfi "fps=${FPS},scale=${WIDTH}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3" \
    "$GIF_OUT" >/dev/null 2>&1
  rm -f "$palette"
  size_bytes="$(wc -c < "$GIF_OUT" | tr -d ' ')"
  echo "[demo] Saved GIF -> $GIF_OUT ($(du -h "$GIF_OUT" | awk '{print $1}'))"
  if [[ "$size_bytes" -gt 5242880 ]]; then
    echo "[demo] Warning: GIF exceeds 5 MB ($size_bytes bytes); lower DEMO_FPS or DEMO_GIF_WIDTH." >&2
  fi
else
  echo "[demo] Host ffmpeg not installed; skipping GIF conversion (MP4 saved)." >&2
fi

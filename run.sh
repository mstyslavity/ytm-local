#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
PORT="${PORT:-8765}"
URL="http://127.0.0.1:${PORT}"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "Warning: ffmpeg not found on PATH. Install ffmpeg (e.g. 'brew install ffmpeg') for transcoding and HLS playback." >&2
fi

if [ ! -x "$DIR/.venv/bin/uvicorn" ]; then
  echo "Bootstrapping virtual environment in $DIR/.venv..."
  if command -v uv >/dev/null 2>&1; then
    uv venv "$DIR/.venv"
    uv pip install --python "$DIR/.venv/bin/python" -r "$DIR/requirements.txt"
  else
    python3 -m venv "$DIR/.venv"
    "$DIR/.venv/bin/pip" install --upgrade pip
    "$DIR/.venv/bin/pip" install -r "$DIR/requirements.txt"
  fi
fi

if command -v open >/dev/null 2>&1; then
  (sleep 1.2 && open "$URL") &
elif command -v xdg-open >/dev/null 2>&1; then
  (sleep 1.2 && xdg-open "$URL") &
fi

exec "$DIR/.venv/bin/uvicorn" app.main:app --app-dir "$DIR" --host 127.0.0.1 --port "$PORT"

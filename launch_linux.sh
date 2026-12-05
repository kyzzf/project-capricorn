#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PID_FILE="/tmp/capri-companion.pid"
LOG_FILE="/tmp/capri-companion.log"

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "[CAPRI] uv not found. Install with: curl -LsSf https://astral.sh/uv/install.sh | sh"
  exit 1
fi

cd "$REPO_DIR"

if [ ! -d ".venv" ]; then
  echo "[CAPRI] First run: syncing Python environment..."
  uv sync
fi

if [ -f "$PID_FILE" ]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "Stopping previous CAPRI process (PID $OLD_PID)..."
    kill "$OLD_PID" 2>/dev/null || true
    sleep 0.5
  fi
  rm -f "$PID_FILE"
fi

echo "Launching CAPRI desktop companion on Linux..."
echo "Log: $LOG_FILE"
nohup uv run main.py --mode desktop "$@" >"$LOG_FILE" 2>&1 &
NEW_PID=$!
echo "$NEW_PID" > "$PID_FILE"
echo "CAPRI desktop companion is live (PID $NEW_PID)."

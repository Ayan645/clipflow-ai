#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -d ".venv" ]; then
  echo "Missing .venv. Create it with python3.11 -m venv .venv && pip install -e '.[apple,dev]'"
  exit 1
fi

echo "Starting ClipFlow AI backend on http://127.0.0.1:8742 ..."
.venv/bin/uvicorn clipflow.main:app --host 127.0.0.1 --port 8742 --reload &
BACK_PID=$!

echo "Starting ClipFlow AI Vite frontend on http://127.0.0.1:5173 ..."
(cd frontend && npm run dev) &
FRONT_PID=$!

trap 'kill $BACK_PID $FRONT_PID 2>/dev/null || true' EXIT INT TERM
wait

#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [ ! -d ".venv" ]; then
  echo "Missing .venv. Create it with python3.11 -m venv .venv && pip install -e '.[apple,dev]'"
  exit 1
fi

if [ ! -f "frontend/dist/index.html" ]; then
  echo "Building frontend SPA bundle..."
  (cd frontend && npm install && npm run build)
fi

echo "Starting ClipFlow AI at http://127.0.0.1:8742 ..."
exec .venv/bin/uvicorn clipflow.main:app --host 127.0.0.1 --port 8742

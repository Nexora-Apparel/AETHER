#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$(pwd)"

exec uvicorn backend.app.api.openrouter_app:create_openrouter_app \
  --factory \
  --host "${AETHER_HOST:-127.0.0.1}" \
  --port "${AETHER_PORT:-8000}"

#!/usr/bin/env bash
set -euo pipefail

if [[ -f .env ]]; then
  set -a
  # Local-only configuration; .env is excluded by .gitignore.
  source .env
  set +a
fi

if [[ -z "${AETHER_BOOTSTRAP_TOKEN:-}" ]]; then
  echo "AETHER_BOOTSTRAP_TOKEN is required; generate one with Python secrets." >&2
  exit 1
fi

if [[ "$AETHER_BOOTSTRAP_TOKEN" == REPLACE_* ]]; then
  echo "Replace the template bootstrap token with a generated secret." >&2
  exit 1
fi

if (( ${#AETHER_BOOTSTRAP_TOKEN} < 32 )); then
  echo "AETHER_BOOTSTRAP_TOKEN must be at least 32 characters." >&2
  exit 1
fi

export AETHER_DB_PATH="${AETHER_DB_PATH:-data/aether.sqlite3}"
HOST="${AETHER_HOST:-127.0.0.1}"
PORT="${AETHER_PORT:-8000}"

mkdir -p "$(dirname "$AETHER_DB_PATH")"
exec python -m uvicorn backend.app.api.app:app \
  --host "$HOST" \
  --port "$PORT" \
  --no-access-log

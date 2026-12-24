#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

if [[ -z "${AETHER_BOOTSTRAP_TOKEN:-}" || ${#AETHER_BOOTSTRAP_TOKEN} -lt 32 || "$AETHER_BOOTSTRAP_TOKEN" == REPLACE_* ]]; then
  echo "AETHER_BOOTSTRAP_TOKEN must contain at least 32 characters in .env" >&2
  exit 1
fi
if [[ -z "${AETHER_CHECKPOINT_KEY:-}" ]]; then
  echo "AETHER_CHECKPOINT_KEY is required; generate it using the local development guide" >&2
  exit 1
fi

python -c 'import os; from backend.app.persistence.sqlite_checkpoints import decode_checkpoint_key; decode_checkpoint_key(os.environ["AETHER_CHECKPOINT_KEY"])'

exec python -m uvicorn backend.app.api.mock_app:app \
  --host 127.0.0.1 \
  --port "${AETHER_PORT:-8000}"

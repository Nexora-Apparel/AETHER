#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

for variable in AETHER_BOOTSTRAP_TOKEN AETHER_CHECKPOINT_KEY OPENROUTER_API_KEY; do
  if [[ -z "${!variable:-}" ]]; then
    echo "$variable is required for the OpenRouter worker." >&2
    exit 1
  fi
done

if [[ "$AETHER_BOOTSTRAP_TOKEN" == REPLACE_* ]]; then
  echo "Replace the template bootstrap token with a generated secret." >&2
  exit 1
fi

if (( ${#AETHER_BOOTSTRAP_TOKEN} < 32 )); then
  echo "AETHER_BOOTSTRAP_TOKEN must contain at least 32 characters." >&2
  exit 1
fi

export PYTHONPATH="${PYTHONPATH:+$PYTHONPATH:}$(pwd)"
export AETHER_DB_PATH="${AETHER_DB_PATH:-data/aether.sqlite3}"
mkdir -p "$(dirname "$AETHER_DB_PATH")"

exec uvicorn backend.app.api.openrouter_app:create_openrouter_app \
  --factory \
  --host "${AETHER_HOST:-127.0.0.1}" \
  --port "${AETHER_PORT:-8000}" \
  --no-access-log

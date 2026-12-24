#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ ! -f .env ]]; then
  echo "Codespaces configuration is missing; run the post-create setup again." >&2
  exit 1
fi

set -a
source .env
set +a

mkdir -p data
if [[ -f data/codespaces-server.pid ]]; then
  old_pid="$(cat data/codespaces-server.pid)"
  if [[ "$old_pid" =~ ^[0-9]+$ ]] && kill -0 "$old_pid" 2>/dev/null; then
    exit 0
  fi
  rm -f data/codespaces-server.pid
fi

nohup python -m uvicorn backend.app.api.mock_app:app \
  --host 0.0.0.0 --port "${AETHER_PORT:-8000}" --no-access-log \
  > data/codespaces-server.log 2>&1 &
echo "$!" > data/codespaces-server.pid

python - <<'PY'
import time
import urllib.error
import urllib.request

url = "http://127.0.0.1:8000/"
for _ in range(40):
    try:
        with urllib.request.urlopen(url, timeout=1) as response:
            if response.status == 200:
                print("AETHER mock control panel is ready on forwarded port 8000.")
                break
    except (OSError, urllib.error.URLError):
        time.sleep(0.5)
else:
    raise SystemExit("AETHER did not start. Inspect data/codespaces-server.log.")
PY

"""Local smoke-test ASGI app backed only by the deterministic mock provider."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException

from backend.app.api.app import create_app
from backend.app.persistence.sqlite_checkpoints import decode_checkpoint_key
from backend.app.tasks.factory import build_mock_worker


database_path = os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3")
encoded_key = os.environ.get("AETHER_CHECKPOINT_KEY")
if not encoded_key:
    raise RuntimeError("AETHER_CHECKPOINT_KEY is required for the local mock worker")

worker = build_mock_worker(
    database_path,
    decode_checkpoint_key(encoded_key),
    worker_id=os.environ.get("AETHER_WORKER_ID", "local-mock-worker"),
    mock_response=os.environ.get("AETHER_MOCK_RESPONSE", "AETHER mock response"),
)
app = create_app(database_path=database_path, worker=worker)

# This helper exists only in a private GitHub Codespaces mock environment.
# It is disabled for ordinary local runs and production deployments.
if os.environ.get("AETHER_CODESPACES_SETUP") == "1":
    @app.get("/__codespaces/bootstrap-token", include_in_schema=False)
    def codespaces_bootstrap_token():
        token_path = Path("data/codespaces-bootstrap-token.txt")
        try:
            token = token_path.read_text(encoding="utf-8").strip()
        except OSError:
            raise HTTPException(status_code=404, detail="Setup token unavailable") from None
        if len(token) < 32:
            raise HTTPException(status_code=404, detail="Setup token unavailable")
        return {"token": token}

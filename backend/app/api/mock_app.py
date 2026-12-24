"""Local smoke-test ASGI app backed only by the deterministic mock provider."""
from __future__ import annotations

import os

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

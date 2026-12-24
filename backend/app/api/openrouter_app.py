"""Environment-configured ASGI factory for the optional OpenRouter free worker."""
from __future__ import annotations

import os
from pathlib import Path

from backend.app.api.app import create_app
from backend.app.persistence.sqlite_checkpoints import decode_checkpoint_key
from backend.app.tasks.factory import build_openrouter_worker


def create_openrouter_app():
    """Create a local API + worker; all required secrets come from environment."""
    api_key = os.environ.get("OPENROUTER_API_KEY", "")
    checkpoint_key = os.environ.get("AETHER_CHECKPOINT_KEY", "")
    bootstrap_token = os.environ.get("AETHER_BOOTSTRAP_TOKEN", "")
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY must be configured")
    if not checkpoint_key:
        raise RuntimeError("AETHER_CHECKPOINT_KEY must be configured")
    if len(bootstrap_token) < 32:
        raise RuntimeError("AETHER_BOOTSTRAP_TOKEN must contain at least 32 characters")

    database_path = Path(os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3"))
    model_id = os.environ.get(
        "OPENROUTER_MODEL_ID", "nvidia/nemotron-3.5-super-vl:free"
    )
    worker = build_openrouter_worker(
        database_path,
        decode_checkpoint_key(checkpoint_key),
        api_key,
        model_id=model_id,
    )
    return create_app(
        database_path=database_path,
        bootstrap_token=bootstrap_token,
        checkpoint_key=checkpoint_key,
        worker=worker,
    )

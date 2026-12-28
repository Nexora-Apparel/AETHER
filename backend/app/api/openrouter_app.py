"""Environment-configured ASGI factory for the optional OpenRouter free worker."""
from __future__ import annotations

import os
from pathlib import Path

from backend.app.api.app import create_app
from backend.app.persistence.sqlite_checkpoints import decode_checkpoint_key
from backend.app.tasks.factory import build_openrouter_worker


def create_openrouter_app():
    """Create the local API without requiring a model-provider key.

    When OPENROUTER_API_KEY is configured, attach the optional OpenRouter worker.
    Without it, the API boots in API-only mode; queued tasks are not executed by
    this local process. Cloudflare Cron remains the keyless hosted AI worker.
    """
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    checkpoint_key = os.environ.get("AETHER_CHECKPOINT_KEY", "").strip()
    bootstrap_token = os.environ.get("AETHER_BOOTSTRAP_TOKEN", "")
    if len(bootstrap_token) < 32:
        raise RuntimeError("AETHER_BOOTSTRAP_TOKEN must contain at least 32 characters")

    worker = None
    if api_key:
        if not checkpoint_key:
            raise RuntimeError("AETHER_CHECKPOINT_KEY must be configured when the optional OpenRouter worker is enabled")
        database_path = Path(os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3"))
        model_id = os.environ.get("OPENROUTER_MODEL_ID", "z-ai/glm-5.3:free")
        worker = build_openrouter_worker(
            database_path,
            decode_checkpoint_key(checkpoint_key),
            api_key,
            model_id=model_id,
        )
    else:
        database_path = Path(os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3"))

    return create_app(
        database_path=database_path,
        bootstrap_token=bootstrap_token,
        checkpoint_key=checkpoint_key or None,
        worker=worker,
    )

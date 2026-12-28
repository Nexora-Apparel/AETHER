"""Cloudflare Python Worker entrypoint for the AETHER FastAPI service.

This initial entrypoint intentionally exposes only a health check. The existing
SQLite repositories are not imported here: D1 persistence adapters and API
parity must pass before authenticated routes are enabled.
"""
from fastapi import FastAPI, HTTPException
from workers import asgi, env

from src.d1 import D1Database

app = FastAPI(
    title="AETHER",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


@app.get("/healthz")
async def health():
    try:
        migration = await D1Database(env.AETHER_DB).fetch_one(
            "SELECT version FROM schema_migrations WHERE version = ?",
            ("0001_initial",),
        )
    except Exception:
        raise HTTPException(status_code=503, detail="AETHER storage is unavailable") from None

    if migration is None:
        raise HTTPException(status_code=503, detail="AETHER storage schema is not ready")

    return {
        "status": "ok",
        "runtime": "cloudflare-python",
        "database": "ready",
        "schema": migration["version"],
    }


Default = asgi.entrypoint(app)

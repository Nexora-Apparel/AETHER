"""Cloudflare Python Worker entrypoint for AETHER."""
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import Response
from workers import asgi, env

from src.access import AccessIdentityError, verify_access_jwt
from src.d1 import D1Database
from src.identity_repository import D1AccessIdentityRepository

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
            ("0003_schema_migration_tracking",),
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


@app.get("/v1/me")
async def current_owner(cf_access_jwt_assertion: str | None = Header(
    default=None, alias="Cf-Access-Jwt-Assertion"
)):
    if not cf_access_jwt_assertion:
        raise HTTPException(status_code=401, detail="Cloudflare Access authentication required")

    try:
        identity = await verify_access_jwt(
            cf_access_jwt_assertion,
            team_domain=env.ACCESS_TEAM_DOMAIN,
            audience=env.ACCESS_AUD,
        )
        if identity.email != env.ACCESS_OWNER_EMAIL.strip().casefold():
            raise AccessIdentityError("Identity is not the configured AETHER owner")
        owner = await D1AccessIdentityRepository(
            D1Database(env.AETHER_DB)
        ).register_or_touch(identity)
    except AccessIdentityError:
        raise HTTPException(status_code=401, detail="Cloudflare Access identity rejected") from None
    except Exception:
        raise HTTPException(status_code=503, detail="AETHER identity service unavailable") from None

    return {
        "authenticated": True,
        "owner_id": owner.owner_id,
        "email": owner.email,
        "created_at": owner.created_at,
        "last_seen_at": owner.last_seen_at,
    }


@app.api_route("/{asset_path:path}", methods=["GET", "HEAD", "OPTIONS"])
async def serve_frontend(asset_path: str, request: Request):
    """Serve the PWA through the Workers Static Assets binding."""
    runtime_env = request.scope.get("env")
    assets = runtime_env.get("ASSETS") if isinstance(runtime_env, dict) else getattr(runtime_env, "ASSETS", None)
    if assets is None:
        raise HTTPException(status_code=404, detail="Frontend asset not found")
    asset_url = "https://assets.local/" + asset_path
    try:
        asset_response = await assets.fetch(asset_url)
        body = await asset_response.bytes()
    except Exception:
        raise HTTPException(status_code=404, detail="Frontend asset not found") from None
    content_type = asset_response.headers.get("content-type")
    headers = {"cache-control": "public, max-age=300"}
    if content_type:
        headers["content-type"] = content_type
    return Response(content=body, status_code=asset_response.status, headers=headers)


Default = asgi.entrypoint(app)

"""Cloudflare Python Worker entrypoint for AETHER."""
from fastapi import FastAPI, Header, HTTPException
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


Default = asgi.entrypoint(app)

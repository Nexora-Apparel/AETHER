"""Cloudflare Python Worker entrypoint for AETHER."""
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import Response
from workers import asgi, env

from access import AccessIdentityError, verify_access_jwt
from crypto import encrypt_task_input
from d1 import D1Database
from identity_repository import D1AccessIdentityRepository
from task_repository import D1TaskRepository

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


async def _verified_owner(assertion: str | None):
    if not assertion:
        raise HTTPException(status_code=401, detail="Cloudflare Access authentication required")

    # Keep verification and persistence failures distinct. The previous broad
    # exception handler hid which dependency was unavailable, making production
    # identity failures impossible to diagnose from a safe client response.
    try:
        identity = await verify_access_jwt(
            assertion, team_domain=env.ACCESS_TEAM_DOMAIN, audience=env.ACCESS_AUD
        )
        if identity.email != env.ACCESS_OWNER_EMAIL.strip().casefold():
            raise AccessIdentityError("Identity is not the configured AETHER owner")
    except AccessIdentityError:
        raise HTTPException(status_code=401, detail="Cloudflare Access identity rejected") from None
    except Exception:
        raise HTTPException(status_code=503, detail="AETHER Access verification unavailable") from None

    try:
        return await D1AccessIdentityRepository(
            D1Database(env.AETHER_DB)
        ).register_or_touch(identity)
    except AccessIdentityError:
        raise HTTPException(status_code=403, detail="AETHER owner identity conflicts with its registry") from None
    except Exception:
        raise HTTPException(status_code=503, detail="AETHER identity registry unavailable") from None


@app.get("/v1/diagnostics/crypto")
async def crypto_diagnostic(
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    """Owner-only runtime check; encrypts disposable text without persisting it."""
    owner = await _verified_owner(cf_access_jwt_assertion)
    encryption_key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
    if not encryption_key:
        raise HTTPException(status_code=503, detail="Encryption secret is not bound")
    try:
        nonce, ciphertext = await encrypt_task_input(
            "AETHER runtime encryption self-test",
            key_b64=encryption_key,
            owner_id=owner.owner_id,
            task_id="runtime-self-test",
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Worker encryption runtime check failed") from None
    if len(nonce) != 12 or len(ciphertext) <= 16:
        raise HTTPException(status_code=503, detail="Worker encryption output is invalid")
    return {
        "ok": True,
        "owner_authenticated": True,
        "secret_bound": True,
        "algorithm": "AES-256-GCM",
        "nonce_bytes": len(nonce),
        "ciphertext_bytes": len(ciphertext),
        "plaintext_persisted": False,
    }


@app.get("/v1/me")
async def current_owner(cf_access_jwt_assertion: str | None = Header(
    default=None, alias="Cf-Access-Jwt-Assertion"
)):
    owner = await _verified_owner(cf_access_jwt_assertion)
    return {
        "authenticated": True, "owner_id": owner.owner_id, "email": owner.email,
        "created_at": owner.created_at, "last_seen_at": owner.last_seen_at,
    }


class TaskCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    instruction: str | None = Field(default=None, max_length=16000)
    data_class: Literal["public", "internal", "confidential"] = "confidential"


def _task_payload(task):
    return {
        "task_id": task.task_id, "title": task.title, "data_class": task.data_class,
        "status": task.status.value, "version": task.version,
        "created_at": task.created_at.isoformat(), "updated_at": task.updated_at.isoformat(),
        "events": [
            {
                "event_id": event.event_id, "from_status": event.from_status.value if event.from_status else None,
                "to_status": event.to_status.value, "occurred_at": event.occurred_at.isoformat(),
                "reason": event.reason,
            } for event in task.events
        ],
    }


@app.post("/v1/tasks")
async def create_task(
    payload: TaskCreateRequest,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    repository = D1TaskRepository(D1Database(env.AETHER_DB))
    try:
        if payload.instruction:
            encryption_key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
            if not encryption_key:
                raise HTTPException(
                    status_code=503,
                    detail="Encrypted task input is not configured on this Worker yet",
                )
            task = await repository.create_with_input(
                payload.title, payload.instruction, owner_id=owner.owner_id,
                encryption_key=encryption_key, data_class=payload.data_class,
            )
        else:
            task = await repository.create(
                payload.title, owner_id=owner.owner_id, data_class=payload.data_class
            )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Task could not be stored securely") from None
    return _task_payload(task)


@app.get("/v1/tasks")
async def list_tasks(
    limit: int = 50, offset: int = 0,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    if not 1 <= limit <= 50 or offset < 0:
        raise HTTPException(status_code=422, detail="limit must be 1..50 and offset non-negative")
    try:
        records = await D1TaskRepository(D1Database(env.AETHER_DB)).list_for_owner(
            owner_id=owner.owner_id, limit=limit + 1, offset=offset
        )
    except Exception:
        raise HTTPException(status_code=503, detail="Tasks could not be loaded") from None
    return {
        "items": [_task_payload(task) for task in records[:limit]],
        "has_more": len(records) > limit,
    }


@app.get("/v1/tasks/{task_id}")
async def get_task(
    task_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    task = await D1TaskRepository(D1Database(env.AETHER_DB)).get(
        task_id, owner_id=owner.owner_id
    )
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return _task_payload(task)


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

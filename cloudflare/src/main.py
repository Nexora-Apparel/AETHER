"""Cloudflare Python Worker entrypoint for AETHER."""
import re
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
from chat_repository import D1ChatRepository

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
            ("0005_plugin_foundation",),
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



class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=80)


def _plain_ai_value(value):
    try:
        from pyodide.ffi import to_py
        return to_py(value)
    except (ImportError, TypeError, ValueError):
        return value


@app.post("/v1/chat")
async def chat(
    payload: ChatRequest,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    """Generate a real assistant response and persist both sides encrypted."""
    owner = await _verified_owner(cf_access_jwt_assertion)
    encryption_key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
    ai_binding = getattr(env, "AI", None)
    if not encryption_key or ai_binding is None:
        raise HTTPException(status_code=503, detail="AETHER is not ready to chat yet")

    repository = D1ChatRepository(D1Database(env.AETHER_DB), encryption_key)
    conversation_id = payload.conversation_id
    try:
        history = []
        if conversation_id:
            conversation = await repository.get_for_owner(conversation_id, owner.owner_id)
            if conversation is None:
                raise HTTPException(status_code=404, detail="Chat not found")
            history = await repository.messages_for_owner(
                conversation_id, owner.owner_id, limit=16
            )
        context = [
            {
                "role": "system",
                "content": (
                    "You are AETHER, the user's personal AI assistant. Answer the actual question before offering a greeting or asking what the user needs. "
                    "If the user asks what you can do, give a concrete, honest overview of capabilities that are available in this application now: "
                    "natural-language chat using the GLM-4.7 Flash model, saved conversation history, and private encrypted chat storage. "
                    "Clearly label features that are not yet available, including file attachments, voice conversations, web search, and executable plugins. "
                    "Never imply an unavailable feature works. Give a useful first response even when the user only says hello. "
                    "Use clear everyday language, explain uncertainty honestly, and never claim an action happened unless it actually happened. "
                    "Do not expose private reasoning. Use concise formatting unless the task needs detail."
                ),
            }
        ]
        context.extend(
            {"role": item["role"], "content": item["content"]}
            for item in history if item["role"] in {"user", "assistant"}
        )
        context.append({"role": "user", "content": payload.message.strip()})
        # Bound total context sent to the model, even when a long conversation exists.
        bounded = [context[0]]
        for item in context[1:]:
            bounded.append(item)
        while len(bounded) > 13 or sum(len(str(item["content"])) for item in bounded) > 24000:
            if len(bounded) <= 2:
                break
            bounded.pop(1)

        user_text = payload.message.strip()
        capability_intent = re.search(
            r"\\b(what can you do|what are your capabilities|your capabilities|"
            r"current capabilities|what features do you have|explain your features|"
            r"what can you actually do|what are you capable of)\\b",
            user_text,
            flags=re.IGNORECASE,
        )
        if capability_intent:
            answer = (
                "I’m AETHER, your personal AI assistant. Here’s what is working now:\\n\\n"
                "• **AI chat:** I can answer questions, explain topics, help plan work, and draft content using GLM-4.7 Flash.\\n"
                "• **Saved conversations:** Your chats can be reopened from the conversation history.\\n"
                "• **Private chat storage:** Conversation messages are encrypted before they are stored in your account.\\n\\n"
                "**Still being developed:** file uploads and analysis, full web research, voice conversations, and executable plugins. "
                "Those features are not available yet, so I won’t pretend I can use them.\\n\\n"
                "You can start by asking me a question or giving me a task in this chat."
            )
        else:
            raw_result = await ai_binding.run(
                "@cf/zai-org/glm-4.7-flash",
                {
                    "messages": bounded,
                    "max_tokens": 768,
                    "temperature": 0.6,
                    "chat_template_kwargs": {"enable_thinking": False},
                },
            )
            result = _plain_ai_value(raw_result)
            if not isinstance(result, dict):
                raise RuntimeError("The assistant returned an unreadable response")
            choices = result.get("choices") or []
            if not choices:
                raise RuntimeError("The assistant returned no answer")
            choice = choices[0]
            if not isinstance(choice, dict):
                choice = _plain_ai_value(choice)
            message = choice.get("message") or {}
            if not isinstance(message, dict):
                message = _plain_ai_value(message)
            answer = message.get("content")
            if not isinstance(answer, str) or not answer.strip():
                raise RuntimeError("The assistant returned an empty answer")
        conversation_id, title = await repository.save_turn(
            owner_id=owner.owner_id,
            conversation_id=conversation_id,
            user_text=payload.message.strip(),
            assistant_text=answer.strip(),
        )
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "title": title,
            "answer": answer.strip(),
            "model": "GLM-4.7 Flash",
        }
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=503,
            detail="AETHER couldn’t answer just now. Please try again shortly.",
        ) from None


@app.get("/v1/conversations")
async def list_conversations(
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Chat storage is not configured")
        items = await D1ChatRepository(D1Database(env.AETHER_DB), key).list_for_owner(
            owner.owner_id, limit=50
        )
        return {"items": items}
    except Exception:
        raise HTTPException(status_code=503, detail="Your chats couldn’t be loaded") from None


@app.get("/v1/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Chat storage is not configured")
        repository = D1ChatRepository(D1Database(env.AETHER_DB), key)
        conversation = await repository.get_for_owner(conversation_id, owner.owner_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="Chat not found")
        messages = await repository.messages_for_owner(
            conversation_id, owner.owner_id, limit=80
        )
        return {"conversation": conversation, "messages": messages}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="This chat couldn’t be opened") from None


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

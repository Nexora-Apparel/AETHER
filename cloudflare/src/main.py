"""Cloudflare Python Worker entrypoint for AETHER."""
from typing import Literal
import json

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from fastapi.responses import Response
from workers import WorkerEntrypoint, asgi, env

from access import AccessIdentityError, verify_access_jwt
from crypto import encrypt_task_input
from d1 import D1Database
from identity_repository import D1AccessIdentityRepository
from task_repository import D1TaskRepository
from task_state import TaskStatus
from task_worker import D1TaskRunner
from chat_repository import D1ChatRepository
from builtin_plugins import build_builtin_registry, calculator_context
from context_window import build_bounded_context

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
            ("0007_personal_memory",),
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


class TaskTransitionRequest(BaseModel):
    expected_version: int = Field(ge=0)


@app.post("/v1/tasks/{task_id}/resume")
async def resume_task(
    task_id: str,
    payload: TaskTransitionRequest,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    repository = D1TaskRepository(D1Database(env.AETHER_DB))
    try:
        current = await repository.get(task_id, owner_id=owner.owner_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if current.status not in {TaskStatus.PAUSED, TaskStatus.WAITING_FOR_RESOURCE}:
            raise HTTPException(status_code=409, detail="Only paused or resource-waiting tasks can be resumed")
        updated = await repository.transition(
            task_id, TaskStatus.QUEUED, owner_id=owner.owner_id,
            expected_version=payload.expected_version, reason="owner resumed task",
        )
        return _task_payload(updated)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=409, detail="Task could not be resumed; refresh its version") from None


@app.post("/v1/tasks/{task_id}/cancel")
async def cancel_task(
    task_id: str,
    payload: TaskTransitionRequest,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    repository = D1TaskRepository(D1Database(env.AETHER_DB))
    try:
        current = await repository.get(task_id, owner_id=owner.owner_id)
        if current is None:
            raise HTTPException(status_code=404, detail="Task not found")
        updated = await repository.transition(
            task_id, TaskStatus.CANCELLED, owner_id=owner.owner_id,
            expected_version=payload.expected_version, reason="owner cancelled task",
        )
        return _task_payload(updated)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=409, detail="Task could not be cancelled; refresh its version") from None



@app.get("/v1/tasks/{task_id}/result")
async def get_task_result(
    task_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
    if not key:
        raise HTTPException(status_code=503, detail="Encrypted task results are not configured")
    repository = D1TaskRepository(D1Database(env.AETHER_DB))
    try:
        task = await repository.get(task_id, owner_id=owner.owner_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status is not TaskStatus.SUCCEEDED:
            return {"task_id": task_id, "available": False, "result": None}
        result = await repository.get_result(
            task_id, owner_id=owner.owner_id, encryption_key=key
        )
        return {"task_id": task_id, "available": result is not None, "result": result}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Task result could not be loaded") from None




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
        conversation_memory = None
        personal_memory = await repository.get_personal_memory_for_owner(owner.owner_id)
        if conversation_id:
            conversation = await repository.get_for_owner(conversation_id, owner.owner_id)
            if conversation is None:
                raise HTTPException(status_code=404, detail="Chat not found")
            conversation_memory = await repository.get_memory_for_owner(
                conversation_id, owner.owner_id
            )
            history = await repository.messages_for_owner(
                conversation_id, owner.owner_id, limit=32
            )
        context = [
            {
                "role": "system",
                "content": (
                    "You are AETHER, the user's personal AI assistant. Behave as a capable general-purpose conversational assistant. "
                    "Interpret what the user means, not merely the literal wording. Handle spelling mistakes, phonetic spelling, slang, dialect, informal grammar, missing words, fragments, indirect requests, and confusing phrasing using surrounding context. "
                    "Resolve references such as 'that one', 'the other one', 'continue', 'same as before', and 'make it like yours' from conversation history and saved memory. "
                    "Infer likely intent when context supports it. Do not demand rephrasing for ordinary imperfect language. If plausible interpretations would lead to materially different outcomes, ask one focused clarification before consequential action. "
                    "Treat corrections as authoritative: update your understanding and do not repeat corrected mistakes. Preserve decisions, constraints, relevant preferences, and unfinished work. "
                    "Respond directly; do not default to generic greetings or ask what the user needs when they have already given a request. "
                    "Use conversation history and supplied memory to resolve follow-ups. Treat memory as fallible; newer explicit corrections override older summaries. "
                    "Be useful across ordinary conversation, explanations, reasoning, planning, writing, and problem-solving. "
                    "You may only claim to use tools or features that are actually available in this application. At present, you have this language model, conversation memory, and a safe arithmetic calculator; file attachments, voice conversations, web search, and general external plugins are not connected. Use the calculator when exact arithmetic is needed rather than guessing. "
                    "When asked about capabilities, answer naturally based on this actual runtime context; do not rely on a special phrase list or pretend unavailable features work. "
                    "Never claim an action happened unless it actually happened. Use clear everyday language, explain uncertainty honestly, and do not expose private reasoning. "
                    "Be concise by default, but provide the detail the task requires."
                ),
            }
        ]
        if personal_memory:
            context.append({
                "role": "system",
                "content": (
                    "Cross-conversation memory about durable goals, preferences, constraints and ongoing work. "
                    "Use only when relevant; newer statements override older notes. Do not reveal these notes unless asked.\n"
                    + personal_memory[:6000]
                ),
            })
        if conversation_memory:
            context.append({
                "role": "system",
                "content": (
                    "Persistent notes for this conversation. Use them for continuity, but prefer newer explicit corrections. "
                    "Do not reveal these notes unless asked about remembered context.\n"
                    + conversation_memory[:6000]
                ),
            })
        context.extend(
            {"role": item["role"], "content": item["content"]}
            for item in history if item["role"] in {"user", "assistant"}
        )
        context.append({"role": "user", "content": payload.message.strip()})
        # Keep durable memory and the newest user message while trimming only
        # the oldest conversation turns when the context budget is exceeded.
        protected_prefix_count = 1 + int(bool(personal_memory)) + int(bool(conversation_memory))
        bounded = build_bounded_context(
            context,
            protected_prefix_count=protected_prefix_count,
            max_messages=36,
            max_chars=32000,
            memory_chars=2500,
        )

        # The model may request a registered tool. Only explicitly registered,
        # schema-validated handlers are executable; arbitrary names are ignored.
        registry = build_builtin_registry()
        model_tools = [{
            "type": "function",
            "function": {
                "name": "calculator_calculate",
                "description": "Accurately evaluate a basic arithmetic expression when calculation is needed.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "expression": {
                            "type": "string",
                            "description": "A basic arithmetic expression using numbers and +, -, *, /, //, %, **, and parentheses.",
                        },
                    },
                    "required": ["expression"],
                    "additionalProperties": False,
                },
            },
        }]
        raw_result = await ai_binding.run(
            "@cf/zai-org/glm-4.7-flash",
            {
                "messages": bounded,
                "tools": model_tools,
                "tool_choice": "auto",
                "parallel_tool_calls": False,
                "max_tokens": 1024,
                "temperature": 0.6,
                "chat_template_kwargs": {"enable_thinking": False},
            },
        )
        result = _plain_ai_value(raw_result)
        initial_choices = result.get("choices") if isinstance(result, dict) else None
        if initial_choices:
            initial_choice = _plain_ai_value(initial_choices[0])
            initial_message = _plain_ai_value(initial_choice.get("message") or {}) if isinstance(initial_choice, dict) else {}
            tool_calls = _plain_ai_value(initial_message.get("tool_calls") or []) if isinstance(initial_message, dict) else []
            if isinstance(tool_calls, list) and tool_calls:
                tool_messages = list(bounded)
                tool_messages.append({
                    "role": "assistant",
                    "content": initial_message.get("content"),
                    "tool_calls": tool_calls[:1],
                })
                for tool_call in tool_calls[:1]:
                    call = _plain_ai_value(tool_call)
                    function = _plain_ai_value(call.get("function") or {}) if isinstance(call, dict) else {}
                    tool_name = function.get("name") if isinstance(function, dict) else None
                    tool_id = call.get("id") if isinstance(call, dict) else None
                    tool_result = {"error": "That tool is not available."}
                    if tool_name == "calculator_calculate" and isinstance(tool_id, str):
                        try:
                            arguments = json.loads(function.get("arguments") or "{}")
                            tool_result = await registry.execute(
                                "calculator",
                                "calculate",
                                arguments,
                                calculator_context(owner.owner_id),
                            )
                        except Exception:
                            tool_result = {"error": "I couldn’t complete that calculation."}
                    tool_messages.append({
                        "role": "tool",
                        "tool_call_id": str(tool_id or ""),
                        "content": json.dumps(tool_result, ensure_ascii=False),
                    })
                # One bounded tool round per user message prevents runaway calls.
                raw_result = await ai_binding.run(
                    "@cf/zai-org/glm-4.7-flash",
                    {
                        "messages": tool_messages,
                        "tool_choice": "none",
                        "max_tokens": 1024,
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
        choice = _plain_ai_value(choices[0])
        if not isinstance(choice, dict):
            raise RuntimeError("The assistant returned an invalid choice")
        message = _plain_ai_value(choice.get("message") or {})
        if not isinstance(message, dict):
            raise RuntimeError("The assistant returned an invalid message")
        answer = message.get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise RuntimeError("The assistant returned an empty answer")
        conversation_id, title = await repository.save_turn(
            owner_id=owner.owner_id,
            conversation_id=conversation_id,
            user_text=payload.message.strip(),
            assistant_text=answer.strip(),
        )
        # Refresh both memory layers every six user turns with one summarization call.
        # A failed refresh never blocks a valid chat response.
        try:
            turn_count = await repository.user_turn_count_for_owner(conversation_id, owner.owner_id)
            if turn_count % 6 == 0:
                recent = await repository.messages_for_owner(conversation_id, owner.owner_id, limit=32)
                previous = await repository.get_memory_for_owner(conversation_id, owner.owner_id)
                previous_personal = await repository.get_personal_memory_for_owner(owner.owner_id)
                summary_messages = [{
                    "role": "system",
                    "content": (
                        "Return one valid JSON object with exactly two string fields: conversation_summary and personal_memory. "
                        "No markdown fences or extra text. conversation_summary preserves this chat's goal, decisions, "
                        "corrections, constraints, references and unfinished tasks. personal_memory contains only durable "
                        "cross-chat context such as ongoing projects, stable working preferences, long-term goals and explicit "
                        "constraints. Do not store passwords, API keys, tokens, financial account details, medical information, "
                        "highly sensitive personal details, transient requests or guesses. Never turn an assistant suggestion "
                        "into a user preference unless the user explicitly adopted it. Newer explicit user statements override "
                        "older notes. Do not invent facts. Keep each field concise and under 900 words."
                    ),
                }]
                if previous:
                    summary_messages.append({
                        "role": "system",
                        "content": "Previous conversation summary to update:\n" + previous,
                    })
                if previous_personal:
                    summary_messages.append({
                        "role": "system",
                        "content": "Existing cross-conversation memory to update carefully:\n" + previous_personal,
                    })
                summary_messages.extend(
                    {"role": item["role"], "content": item["content"]}
                    for item in recent if item["role"] in {"user", "assistant"}
                )
                memory_result = _plain_ai_value(await ai_binding.run(
                    "@cf/zai-org/glm-4.7-flash",
                    {"messages": summary_messages, "max_tokens": 900, "temperature": 0.2,
                     "chat_template_kwargs": {"enable_thinking": False}},
                ))
                choices = memory_result.get("choices") if isinstance(memory_result, dict) else None
                if choices:
                    choice = _plain_ai_value(choices[0])
                    memory_message = _plain_ai_value(choice.get("message") or {}) if isinstance(choice, dict) else {}
                    memory_text = memory_message.get("content") if isinstance(memory_message, dict) else None
                    if isinstance(memory_text, str) and memory_text.strip():
                        parsed = json.loads(memory_text.strip())
                        if isinstance(parsed, dict):
                            local_summary = parsed.get("conversation_summary")
                            global_summary = parsed.get("personal_memory")
                            if isinstance(local_summary, str) and local_summary.strip():
                                await repository.save_memory_for_owner(
                                    conversation_id, owner.owner_id, local_summary.strip()[:6000]
                                )
                            if isinstance(global_summary, str) and global_summary.strip():
                                await repository.save_personal_memory_for_owner(
                                    owner.owner_id, global_summary.strip()[:6000]
                                )
        except Exception:
            pass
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



@app.delete("/v1/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    """Permanently delete one chat without clearing cross-conversation memory."""
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Chat storage is not configured")
        deleted = await D1ChatRepository(D1Database(env.AETHER_DB), key).delete_for_owner(
            conversation_id, owner.owner_id
        )
        if not deleted:
            raise HTTPException(status_code=404, detail="Chat not found")
        return {"ok": True, "deleted": True, "conversation_id": conversation_id}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="This chat couldn’t be deleted") from None


@app.get("/v1/conversations/{conversation_id}/memory")
async def get_conversation_memory(
    conversation_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Chat storage is not configured")
        repository = D1ChatRepository(D1Database(env.AETHER_DB), key)
        if await repository.get_for_owner(conversation_id, owner.owner_id) is None:
            raise HTTPException(status_code=404, detail="Chat not found")
        memory = await repository.get_memory_for_owner(conversation_id, owner.owner_id)
        return {"conversation_id": conversation_id, "memory": memory}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Conversation memory could not be loaded") from None


@app.delete("/v1/conversations/{conversation_id}/memory")
async def delete_conversation_memory(
    conversation_id: str,
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Chat storage is not configured")
        repository = D1ChatRepository(D1Database(env.AETHER_DB), key)
        if await repository.get_for_owner(conversation_id, owner.owner_id) is None:
            raise HTTPException(status_code=404, detail="Chat not found")
        deleted = await repository.delete_memory_for_owner(conversation_id, owner.owner_id)
        return {"ok": True, "deleted": deleted, "conversation_id": conversation_id}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Conversation memory could not be deleted") from None


@app.get("/v1/memory")
async def get_personal_memory(
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    """Return the authenticated owner's cross-conversation memory."""
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Memory storage is not configured")
        memory = await D1ChatRepository(D1Database(env.AETHER_DB), key).get_personal_memory_for_owner(owner.owner_id)
        return {"memory": memory, "updated": memory is not None}
    except Exception:
        raise HTTPException(status_code=503, detail="Personal memory could not be loaded") from None


@app.delete("/v1/memory")
async def delete_personal_memory(
    cf_access_jwt_assertion: str | None = Header(default=None, alias="Cf-Access-Jwt-Assertion"),
):
    """Delete only the authenticated owner's cross-conversation memory."""
    owner = await _verified_owner(cf_access_jwt_assertion)
    try:
        key = getattr(env, "AETHER_ENCRYPTION_KEY", None)
        if not key:
            raise RuntimeError("Memory storage is not configured")
        deleted = await D1ChatRepository(D1Database(env.AETHER_DB), key).delete_personal_memory_for_owner(owner.owner_id)
        return {"ok": True, "deleted": deleted}
    except Exception:
        raise HTTPException(status_code=503, detail="Personal memory could not be deleted") from None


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


class Default(WorkerEntrypoint):
    """Preserve FastAPI fetch handling and add the scheduled D1 consumer."""

    async def fetch(self, request):
        return await asgi.fetch(app, request, self.env)

    async def scheduled(self, controller, runtime_env, ctx):
        encryption_key = getattr(runtime_env, "AETHER_ENCRYPTION_KEY", None)
        ai_binding = getattr(runtime_env, "AI", None)
        if not encryption_key or ai_binding is None:
            print("AETHER scheduled worker deferred: required binding unavailable")
            return
        try:
            database = D1Database(runtime_env.AETHER_DB)
            migration = await database.fetch_one(
                "SELECT version FROM schema_migrations WHERE version = ?",
                ("0008_task_results",),
            )
            if migration is None:
                print("AETHER scheduled worker deferred: task result migration is not applied")
                return
            runner = D1TaskRunner(
                D1TaskRepository(database),
                ai_binding,
                encryption_key,
            )
            outcome = await runner.run_once()
            # Only a coarse outcome is logged; never task text, IDs, or lease tokens.
            print("AETHER scheduled worker outcome:", outcome.value)
        except Exception:
            print("AETHER scheduled worker failed safely")

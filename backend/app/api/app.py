"""AETHER authenticated API for identity, durable tasks, approvals, and results."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from backend.app.models.contracts import MessageRole, TextPart
from backend.app.orchestration.checkpoints import AgentCheckpointStore
from backend.app.orchestration.serialization import ConversationSerializationError
from backend.app.persistence.sqlite_approvals import ApprovalConflict, SQLiteApprovalRepository
from backend.app.persistence.sqlite_checkpoints import CheckpointError, SQLiteCheckpointRepository, decode_checkpoint_key
from backend.app.persistence.sqlite_sessions import SQLiteSessionRepository, SessionRecord
from backend.app.persistence.sqlite_memory import (
    MemoryConflict, MemoryError, MemoryKind, MemorySensitivity, SQLiteMemoryRepository,
)
from backend.app.persistence.sqlite_task_inputs import (
    SQLiteTaskInputRepository, TaskInputError,
)
from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository, TaskCapacityExceeded
from backend.app.persistence.sqlite_tool_operations import (
    SQLiteToolOperationRepository,
    ToolOperationConflict,
    ToolOperationError,
    ToolOperationStatus,
)
from backend.app.persistence.sqlite_users import SQLiteUserRepository, UserRecord
from backend.app.tasks.worker import TaskWorker
from backend.app.tasks.state import (
    InvalidTaskTransition,
    TaskRecord,
    TaskStatus,
    TaskVersionConflict,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BootstrapInput(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=12, max_length=1024)


class LoginInput(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


class RecoveryInput(StrictModel):
    email: str = Field(min_length=3, max_length=254)
    recovery_code: str = Field(min_length=20, max_length=128)
    new_password: str = Field(min_length=12, max_length=1024)


class CreateTaskInput(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    instruction: str | None = Field(default=None, min_length=1, max_length=16_000)
    data_class: Literal["public", "internal", "confidential"] = "confidential"


class CreateMemoryInput(StrictModel):
    kind: Literal["semantic", "episodic", "procedural"]
    sensitivity: Literal["public", "internal", "confidential"] = "confidential"
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=65_536)
    source: str = Field(min_length=1, max_length=256)
    provenance: str = Field(min_length=1, max_length=2048)
    share_with_model: bool = False
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class UpdateMemoryInput(StrictModel):
    expected_version: int = Field(ge=0)
    sensitivity: Literal["public", "internal", "confidential"]
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=65_536)
    source: str = Field(min_length=1, max_length=256)
    provenance: str = Field(min_length=1, max_length=2048)
    share_with_model: bool
    retention_days: int | None = Field(..., ge=1, le=3650)


class CancelTaskInput(StrictModel):
    expected_version: int = Field(ge=0)


class ResumeTaskInput(StrictModel):
    expected_version: int = Field(ge=0)


class ApprovalActionInput(StrictModel):
    expected_version: int = Field(ge=0)


class ReconcileSucceededInput(StrictModel):
    confirmed: Literal[True]
    expected_version: int = Field(ge=0)
    result: str = Field(max_length=262_144)


class ReconcileNotExecutedInput(StrictModel):
    confirmed: Literal[True]
    expected_version: int = Field(ge=0)


class IdentityContext(BaseModel):
    user_id: str
    email: str
    session_id: str


def _task_payload(task: TaskRecord) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "title": task.title,
        "data_class": task.data_class,
        "status": task.status.value,
        "version": task.version,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "events": [
            {
                "event_id": event.event_id,
                "from_status": event.from_status.value if event.from_status else None,
                "to_status": event.to_status.value,
                "occurred_at": event.occurred_at,
                "reason": event.reason,
            }
            for event in task.events
        ],
    }


def _memory_payload(record) -> dict[str, Any]:
    return {
        "memory_id": record.memory_id,
        "kind": record.kind.value,
        "sensitivity": record.sensitivity.value,
        "title": record.title,
        "content": record.content,
        "source": record.source,
        "provenance": record.provenance,
        "share_with_model": record.share_with_model,
        "retention_until": record.retention_until,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "version": record.version,
    }


def create_app(
    *,
    database_path: str | Path | None = None,
    bootstrap_token: str | None = None,
    checkpoint_key: str | None = None,
    worker: TaskWorker | None = None,
) -> FastAPI:
    db_path = database_path or os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3")
    configured_bootstrap = bootstrap_token or os.environ.get("AETHER_BOOTSTRAP_TOKEN")
    if configured_bootstrap is not None and len(configured_bootstrap) < 32:
        raise ValueError("AETHER_BOOTSTRAP_TOKEN must contain at least 32 characters")

    users = SQLiteUserRepository(db_path)
    sessions = SQLiteSessionRepository(db_path)
    tasks = SQLiteTaskRepository(db_path)
    approvals = SQLiteApprovalRepository(db_path)
    configured_checkpoint_key = (
        checkpoint_key if checkpoint_key is not None
        else os.environ.get("AETHER_CHECKPOINT_KEY")
    )
    decoded_checkpoint_key = (
        decode_checkpoint_key(configured_checkpoint_key)
        if configured_checkpoint_key else None
    )
    checkpoints = (
        AgentCheckpointStore(
            SQLiteCheckpointRepository(db_path, decoded_checkpoint_key)
        )
        if decoded_checkpoint_key is not None
        else None
    )
    operations = (
        SQLiteToolOperationRepository(db_path, decoded_checkpoint_key)
        if decoded_checkpoint_key is not None
        else None
    )
    memory = (
        SQLiteMemoryRepository(db_path, decoded_checkpoint_key)
        if decoded_checkpoint_key is not None
        else None
    )
    task_inputs = (
        SQLiteTaskInputRepository(db_path, decoded_checkpoint_key)
        if decoded_checkpoint_key is not None
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if worker is None:
            yield
            return
        stop_event = asyncio.Event()
        worker_task = asyncio.create_task(worker.run_forever(stop_event))
        app.state.worker_task = worker_task
        try:
            yield
        finally:
            stop_event.set()
            await worker_task

    app = FastAPI(
        title="AETHER API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.users = users
    app.state.sessions = sessions
    app.state.tasks = tasks
    app.state.approvals = approvals
    app.state.checkpoints = checkpoints
    app.state.operations = operations
    app.state.memory = memory
    app.state.task_inputs = task_inputs
    app.state.worker = worker
    app.state.bootstrap_token = configured_bootstrap
    static_dir = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/", include_in_schema=False)
    def control_panel():
        return FileResponse(static_dir / "index.html")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(
            static_dir / "sw.js",
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/"},
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def sanitized_validation_error(request: Request, exc: RequestValidationError):
        # Pydantic errors can include the submitted input; never echo passwords
        # or recovery codes back in validation responses.
        errors = [
            {
                "loc": list(error.get("loc", ())),
                "msg": error.get("msg", "Invalid request"),
                "type": error.get("type", "value_error"),
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    def require_identity(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> tuple[UserRecord, SessionRecord]:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
                headers={"WWW-Authenticate": "Bearer"},
            )
        raw_token = authorization[7:].strip()
        session = request.app.state.sessions.verify(raw_token)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session",
                headers={"WWW-Authenticate": "Bearer"},
            )
        user = request.app.state.users.get_by_id(session.owner_id)
        if user is None or user.disabled_at is not None:
            request.app.state.sessions.revoke(
                session.session_id,
                owner_id=session.owner_id,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired session",
                headers={"WWW-Authenticate": "Bearer"},
            )
        return user, session

    def load_owner_checkpoint(store, task_id: str, owner_id: str):
        try:
            return store.load(task_id, owner_id=owner_id)
        except (CheckpointError, ConversationSerializationError, ValueError):
            raise HTTPException(
                status_code=409,
                detail="Encrypted task state failed integrity or schema validation",
            ) from None

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.post("/v1/auth/bootstrap", status_code=status.HTTP_201_CREATED)
    def bootstrap(payload: BootstrapInput, request: Request):
        configured = request.app.state.bootstrap_token
        supplied = request.headers.get("x-aether-bootstrap-token", "")
        if configured is None or not secrets.compare_digest(supplied, configured):
            raise HTTPException(status_code=403, detail="Bootstrap is unavailable")
        try:
            user, recovery_codes = request.app.state.users.bootstrap_first_user(
                payload.email,
                payload.password,
            )
        except ValueError as exc:
            message = str(exc)
            code = 409 if "already been created" in message else 400
            raise HTTPException(status_code=code, detail=message) from None
        return {
            "user_id": user.user_id,
            "email": user.email,
            "recovery_codes": list(recovery_codes),
            "warning": "Save these recovery codes offline. They are shown only once.",
        }

    @app.post("/v1/auth/login")
    def login(payload: LoginInput, request: Request):
        client_ip = request.client.host if request.client else None
        user = request.app.state.users.authenticate(
            payload.email,
            payload.password,
            client_ip=client_ip,
        )
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid email or password")
        issued = request.app.state.sessions.create(
            owner_id=user.user_id,
            ttl=timedelta(hours=12),
        )
        return {
            "access_token": issued.raw_token,
            "token_type": "bearer",
            "expires_at": issued.expires_at,
            "user": {"user_id": user.user_id, "email": user.email},
        }

    @app.post("/v1/auth/refresh")
    def refresh_session(request: Request):
        authorization = request.headers.get("authorization", "")
        if not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Authentication required")
        raw_token = authorization[7:].strip()
        current_session = request.app.state.sessions.verify(raw_token)
        if current_session is None:
            raise HTTPException(status_code=401, detail="Invalid or expired session")
        user = request.app.state.users.get_by_id(current_session.owner_id)
        if user is None or user.disabled_at is not None:
            request.app.state.sessions.revoke(
                current_session.session_id,
                owner_id=current_session.owner_id,
            )
            raise HTTPException(status_code=401, detail="Invalid or expired session")
        rotated = request.app.state.sessions.rotate(
            raw_token,
            ttl=timedelta(hours=12),
        )
        if rotated is None:
            raise HTTPException(status_code=401, detail="Session was already used or expired")
        return {
            "access_token": rotated.raw_token,
            "token_type": "bearer",
            "expires_at": rotated.expires_at,
            "user": {"user_id": user.user_id, "email": user.email},
        }

    @app.post("/v1/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
    def logout(
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, session = identity
        request.app.state.sessions.revoke(session.session_id, owner_id=user.user_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.post("/v1/auth/recovery-codes")
    def recovery_codes(
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        codes = request.app.state.users.issue_recovery_codes(user.user_id)
        return {
            "recovery_codes": list(codes),
            "warning": "Save these codes offline. They are shown only once.",
        }

    @app.post("/v1/auth/recover")
    def recover(payload: RecoveryInput, request: Request):
        client_ip = request.client.host if request.client else None
        recovered = request.app.state.users.reset_password_with_recovery(
            payload.email,
            payload.recovery_code,
            payload.new_password,
            client_ip=client_ip,
        )
        if not recovered:
            raise HTTPException(status_code=400, detail="Recovery could not be completed")
        return {"recovered": True, "sessions_revoked": True}

    @app.post("/v1/tasks", status_code=status.HTTP_201_CREATED)
    def create_task(
        payload: CreateTaskInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        input_repository = request.app.state.task_inputs
        if payload.instruction is not None and not payload.instruction.strip():
            raise HTTPException(status_code=422, detail="Task instruction must not be empty")
        if payload.instruction is not None and len(payload.instruction.encode("utf-8")) > 16_384:
            raise HTTPException(status_code=422, detail="Task instruction exceeds the 16 KiB limit")
        if payload.instruction is not None and input_repository is None:
            raise HTTPException(
                status_code=503,
                detail="AETHER_CHECKPOINT_KEY is required for encrypted task instructions",
            )
        try:
            task = request.app.state.tasks.create_with_limits(
                payload.title,
                owner_id=user.user_id,
                data_class=payload.data_class,
                initial_status=(
                    TaskStatus.PAUSED if payload.instruction is not None
                    else TaskStatus.QUEUED
                ),
            )
            if payload.instruction is not None:
                try:
                    input_repository.save(
                        task.task_id,
                        payload.instruction,
                        owner_id=user.user_id,
                    )
                except (TaskInputError, ValueError):
                    # A paused task cannot be claimed, so a failed encrypted
                    # write can never execute the shorter title by accident.
                    raise HTTPException(
                        status_code=500,
                        detail="Task instruction could not be stored securely; task remains paused",
                    ) from None
                task = request.app.state.tasks.transition(
                    task.task_id,
                    TaskStatus.QUEUED,
                    owner_id=user.user_id,
                    expected_version=task.version,
                    reason="encrypted task instruction stored",
                )
        except TaskCapacityExceeded:
            raise HTTPException(
                status_code=429,
                detail="Task queue capacity or submission rate limit reached",
                headers={"Retry-After": "60"},
            ) from None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return _task_payload(task)

    @app.get("/v1/tasks")
    def list_tasks(
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        tasks = request.app.state.tasks.list_for_owner(
            owner_id=user.user_id,
            limit=limit + 1,
            offset=offset,
        )
        has_more = len(tasks) > limit
        return {
            "items": [_task_payload(task) for task in tasks[:limit]],
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
        }

    @app.get("/v1/tasks/{task_id}")
    def get_task(
        task_id: str,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return _task_payload(task)

    @app.get("/v1/tasks/{task_id}/result")
    def get_task_result(
        task_id: str,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status is not TaskStatus.SUCCEEDED:
            raise HTTPException(status_code=409, detail="Task has no completed result")
        checkpoint_store = request.app.state.checkpoints
        if checkpoint_store is None:
            raise HTTPException(status_code=503, detail="Encrypted checkpoint key is not configured")
        checkpoint = load_owner_checkpoint(checkpoint_store, task_id, user.user_id)
        if checkpoint is None:
            raise HTTPException(status_code=404, detail="Task result is unavailable")
        final_messages = [
            message for message in reversed(checkpoint.messages)
            if message.role is MessageRole.ASSISTANT and not message.tool_calls
        ]
        if not final_messages:
            raise HTTPException(status_code=409, detail="Task has no final assistant response")
        result_text = "".join(
            part.text for part in final_messages[0].content
            if isinstance(part, TextPart)
        )
        return {
            "task_id": task_id,
            "status": task.status.value,
            "result": result_text,
            "model": checkpoint.model,
            "checkpoint_version": checkpoint.version,
        }

    @app.get("/v1/tasks/{task_id}/events")
    def list_task_events(
        task_id: str,
        request: Request,
        after_index: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        events = task.events[after_index:after_index + limit]
        return {
            "task_id": task_id,
            "after_index": after_index,
            "next_index": after_index + len(events),
            "has_more": after_index + len(events) < task.version + 1,
            "items": [
                {
                    "event_index": after_index + index,
                    "event_id": event.event_id,
                    "from_status": event.from_status.value if event.from_status else None,
                    "to_status": event.to_status.value,
                    "occurred_at": event.occurred_at,
                    "reason": event.reason,
                }
                for index, event in enumerate(events)
            ],
        }

    @app.get("/v1/tasks/{task_id}/events/stream")
    async def stream_task_events(
        task_id: str,
        request: Request,
        after_index: int = Query(default=0, ge=0),
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, session = identity
        initial = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if initial is None:
            raise HTTPException(status_code=404, detail="Task not found")

        async def event_stream():
            cursor = after_index
            started = asyncio.get_running_loop().time()
            last_heartbeat = started
            while True:
                if await request.is_disconnected():
                    return
                authorization = request.headers.get("authorization", "")
                raw_token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
                current_session = request.app.state.sessions.verify(raw_token) if raw_token else None
                current_user = request.app.state.users.get_by_id(user.user_id)
                if (
                    current_session is None
                    or current_session.session_id != session.session_id
                    or current_user is None
                    or current_user.disabled_at is not None
                ):
                    yield "event: error\ndata: {\"detail\":\"session expired or revoked\"}\n\n"
                    return
                task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
                if task is None:
                    yield "event: error\ndata: {\"detail\":\"task unavailable\"}\n\n"
                    return
                while cursor < len(task.events):
                    event = task.events[cursor]
                    payload = {
                        "event_index": cursor,
                        "event_id": event.event_id,
                        "task_id": task_id,
                        "from_status": event.from_status.value if event.from_status else None,
                        "to_status": event.to_status.value,
                        "occurred_at": event.occurred_at.isoformat(),
                        "reason": event.reason,
                    }
                    yield (
                        f"id: {cursor}\nevent: task_event\ndata: "
                        f"{json.dumps(payload, separators=(',', ':'))}\n\n"
                    )
                    cursor += 1
                if task.status in {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}:
                    yield f"event: done\ndata: {json.dumps({'task_id': task_id, 'status': task.status.value})}\n\n"
                    return
                now = asyncio.get_running_loop().time()
                if now - started >= 300:
                    yield "event: timeout\ndata: {\"detail\":\"stream duration limit reached\"}\n\n"
                    return
                if now - last_heartbeat >= 15:
                    yield ": keep-alive\n\n"
                    last_heartbeat = now
                await asyncio.sleep(1)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "X-Accel-Buffering": "no",
            },
        )

    def verify_operation_checkpoint_call(
        request: Request,
        task_id: str,
        owner_id: str,
        record,
    ):
        checkpoint_store = request.app.state.checkpoints
        if checkpoint_store is None:
            raise HTTPException(
                status_code=503,
                detail="Encrypted checkpoint key is required to review external operations",
            )
        checkpoint = checkpoint_store.load(task_id, owner_id=owner_id)
        if checkpoint is None:
            raise HTTPException(
                status_code=409,
                detail="External operation checkpoint is unavailable",
            )
        matches = [
            call for message in checkpoint.messages for call in message.tool_calls
            if call.call_id == record.call_id
        ]
        if (
            len(matches) != 1
            or not request.app.state.operations.matches_call(
                record,
                tool_name=matches[0].name if matches else "",
                call_id=matches[0].call_id if matches else "",
                arguments=dict(matches[0].arguments) if matches else {},
            )
        ):
            raise HTTPException(
                status_code=409,
                detail="External operation does not match its encrypted checkpoint",
            )
        return matches[0]

    def require_memory_repository(request: Request):
        repository = request.app.state.memory
        if repository is None:
            raise HTTPException(
                status_code=503,
                detail="AETHER_CHECKPOINT_KEY is required for encrypted memory",
            )
        return repository

    @app.post("/v1/memory", status_code=201)
    def create_memory(
        payload: CreateMemoryInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        repository = require_memory_repository(request)
        try:
            record = repository.create(
                owner_id=user.user_id,
                kind=payload.kind,
                sensitivity=payload.sensitivity,
                title=payload.title,
                content=payload.content,
                source=payload.source,
                provenance=payload.provenance,
                share_with_model=payload.share_with_model,
                retention_days=payload.retention_days,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"memory": _memory_payload(record)}

    @app.get("/v1/memory")
    def list_memory(
        request: Request,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        kind: Literal["semantic", "episodic", "procedural"] | None = None,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        repository = require_memory_repository(request)
        records = repository.list_for_owner(
            owner_id=user.user_id, limit=limit, offset=offset, kind=kind
        )
        return {"items": [_memory_payload(item) for item in records]}

    @app.get("/v1/memory/{memory_id}")
    def get_memory(
        memory_id: str,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        repository = require_memory_repository(request)
        record = repository.get(memory_id, owner_id=user.user_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Memory record not found")
        return {"memory": _memory_payload(record)}

    @app.put("/v1/memory/{memory_id}")
    def update_memory(
        memory_id: str,
        payload: UpdateMemoryInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        repository = require_memory_repository(request)
        try:
            record = repository.update(
                memory_id,
                owner_id=user.user_id,
                expected_version=payload.expected_version,
                title=payload.title,
                content=payload.content,
                source=payload.source,
                provenance=payload.provenance,
                sensitivity=payload.sensitivity,
                share_with_model=payload.share_with_model,
                retention_days=payload.retention_days,
            )
        except MemoryConflict:
            raise HTTPException(status_code=409, detail="Memory version conflict") from None
        except MemoryError:
            raise HTTPException(status_code=404, detail="Memory record not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {"memory": _memory_payload(record)}

    @app.delete("/v1/memory/{memory_id}")
    def delete_memory(
        memory_id: str,
        request: Request,
        expected_version: int = Query(ge=0),
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        repository = require_memory_repository(request)
        try:
            deleted = repository.delete(
                memory_id, owner_id=user.user_id, expected_version=expected_version
            )
        except MemoryConflict:
            raise HTTPException(status_code=409, detail="Memory version conflict") from None
        if not deleted:
            raise HTTPException(status_code=404, detail="Memory record not found")
        return {"deleted": True, "memory_id": memory_id}

    @app.get("/v1/tasks/{task_id}/operations")
    def list_task_operations(
        task_id: str,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        operation_repository = request.app.state.operations
        if operation_repository is None:
            raise HTTPException(
                status_code=503,
                detail="Encrypted checkpoint key is required for operation records",
            )
        records = operation_repository.list_for_task(
            task_id, owner_id=user.user_id
        )
        items = []
        for record in records:
            call = verify_operation_checkpoint_call(
                request, task_id, user.user_id, record
            )
            items.append({
                "idempotency_key": record.idempotency_key,
                "tool_name": record.tool_name,
                "call_id": record.call_id,
                "arguments": dict(call.arguments),
                "arguments_digest": record.arguments_digest,
                "status": record.status.value,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "result": record.result,
            })
        return {"items": items}

    def get_reconcilable_operation(
        task_id: str,
        idempotency_key: str,
        payload_version: int,
        request: Request,
        user: UserRecord,
    ):
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status not in {TaskStatus.WAITING_FOR_RESOURCE, TaskStatus.PAUSED}:
            raise HTTPException(
                status_code=409,
                detail="Task must be paused or waiting for a resource before reconciliation",
            )
        if task.version != payload_version:
            raise HTTPException(status_code=409, detail="Task version conflict")
        operation_repository = request.app.state.operations
        if operation_repository is None:
            raise HTTPException(
                status_code=503,
                detail="Encrypted checkpoint key is required for operation reconciliation",
            )
        records = operation_repository.list_for_task(
            task_id, owner_id=user.user_id
        )
        record = next(
            (item for item in records if item.idempotency_key == idempotency_key),
            None,
        )
        if record is None:
            raise HTTPException(status_code=404, detail="External operation not found")
        if record.status not in {
            ToolOperationStatus.STARTED, ToolOperationStatus.UNCERTAIN,
        }:
            raise HTTPException(
                status_code=409,
                detail="External operation is not in a reconcilable state",
            )
        verify_operation_checkpoint_call(
            request, task_id, user.user_id, record
        )
        return task, record, operation_repository

    @app.post("/v1/tasks/{task_id}/operations/{idempotency_key}/reconcile-succeeded")
    def reconcile_operation_succeeded(
        task_id: str,
        idempotency_key: str,
        payload: ReconcileSucceededInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task, record, operation_repository = get_reconcilable_operation(
            task_id, idempotency_key, payload.expected_version, request, user
        )
        try:
            updated = operation_repository.reconcile_succeeded(
                idempotency_key,
                payload.result,
                owner_id=user.user_id,
                expected_task_version=payload.expected_version,
            )
        except ToolOperationConflict:
            raise HTTPException(status_code=409, detail="Task or operation changed; reload and retry") from None
        except ToolOperationError:
            raise HTTPException(status_code=404, detail="External operation not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        return {
            "operation": {
                "idempotency_key": updated.idempotency_key,
                "status": updated.status.value,
                "updated_at": updated.updated_at,
                "result": updated.result,
            },
            "task": _task_payload(task),
            "next_step": "Resume the task using its current expected_version.",
        }

    @app.post("/v1/tasks/{task_id}/operations/{idempotency_key}/reconcile-not-executed")
    def reconcile_operation_not_executed(
        task_id: str,
        idempotency_key: str,
        payload: ReconcileNotExecutedInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task, record, operation_repository = get_reconcilable_operation(
            task_id, idempotency_key, payload.expected_version, request, user
        )
        try:
            updated = operation_repository.reconcile_not_executed(
                idempotency_key,
                owner_id=user.user_id,
                expected_task_version=payload.expected_version,
            )
        except ToolOperationConflict:
            raise HTTPException(status_code=409, detail="Task or operation changed; reload and retry") from None
        except ToolOperationError:
            raise HTTPException(status_code=404, detail="External operation not found") from None
        return {
            "operation": {
                "idempotency_key": updated.idempotency_key,
                "status": updated.status.value,
                "updated_at": updated.updated_at,
            },
            "task": _task_payload(task),
            "next_step": "Resume the task using its current expected_version.",
        }

    @app.get("/v1/tasks/{task_id}/approvals")
    def list_task_approvals(
        task_id: str,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        records = request.app.state.approvals.list_for_task(
            task_id, owner_id=user.user_id
        )
        if not records:
            return {"items": []}
        checkpoint_store = request.app.state.checkpoints
        if checkpoint_store is None:
            raise HTTPException(
                status_code=503,
                detail="Encrypted checkpoint key is required to review pending actions",
            )
        checkpoint = checkpoint_store.load(task_id, owner_id=user.user_id)
        if checkpoint is None:
            raise HTTPException(status_code=409, detail="Pending action checkpoint is unavailable")
        all_calls = [
            call for message in checkpoint.messages for call in message.tool_calls
        ]
        items = []
        for record in records:
            matches = [call for call in all_calls if call.call_id == record.call_id]
            call = matches[0] if len(matches) == 1 else None
            if call is None or not request.app.state.approvals.matches_call(
                record,
                tool_name=call.name,
                call_id=call.call_id,
                arguments=dict(call.arguments),
            ):
                raise HTTPException(status_code=409, detail="Pending action integrity check failed")
            items.append({
                "approval_id": record.approval_id,
                "tool_name": record.tool_name,
                "call_id": record.call_id,
                "arguments": dict(call.arguments),
                "status": record.status.value,
                "expires_at": record.expires_at,
            })
        return {"items": items}

    @app.post("/v1/tasks/{task_id}/approvals/{approval_id}/approve")
    def approve_task_action(
        task_id: str,
        approval_id: str,
        payload: ApprovalActionInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status is not TaskStatus.WAITING_FOR_APPROVAL:
            raise HTTPException(status_code=409, detail="Task is not waiting for approval")
        if task.version != payload.expected_version:
            raise HTTPException(status_code=409, detail="Task version conflict")
        record = request.app.state.approvals.get(
            approval_id, owner_id=user.user_id
        )
        if record is None or record.task_id != task_id:
            raise HTTPException(status_code=404, detail="Approval not found")
        checkpoint_store = request.app.state.checkpoints
        if checkpoint_store is None:
            raise HTTPException(status_code=503, detail="Encrypted checkpoint key is not configured")
        checkpoint = checkpoint_store.load(task_id, owner_id=user.user_id)
        if checkpoint is None:
            raise HTTPException(status_code=409, detail="Pending action checkpoint is unavailable")
        matches = [
            call for message in checkpoint.messages for call in message.tool_calls
            if call.call_id == record.call_id
        ]
        if len(matches) != 1:
            raise HTTPException(status_code=409, detail="Pending tool call is missing or duplicated")
        call = matches[0]
        if not request.app.state.approvals.matches_call(
            record, tool_name=call.name, call_id=call.call_id,
            arguments=dict(call.arguments),
        ):
            raise HTTPException(status_code=409, detail="Pending action integrity check failed")
        try:
            approval_result = request.app.state.approvals.approve_and_requeue(
                approval_id,
                task_id=task_id,
                owner_id=user.user_id,
                expected_task_version=payload.expected_version,
                tool_name=call.name,
                call_id=call.call_id,
                arguments=dict(call.arguments),
            )
            if approval_result is None:
                raise HTTPException(status_code=409, detail="Approval expired or is no longer pending")
            approved, updated = approval_result
        except ApprovalConflict:
            raise HTTPException(status_code=409, detail="Approval does not match pending action") from None
        except TaskVersionConflict:
            raise HTTPException(status_code=409, detail="Task version conflict") from None
        except InvalidTaskTransition:
            raise HTTPException(status_code=409, detail="Task cannot be requeued") from None
        if updated is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return {
            "approval": {
                "approval_id": approved.approval_id,
                "status": approved.status.value,
            },
            "task": _task_payload(updated),
        }

    @app.post("/v1/tasks/{task_id}/approvals/{approval_id}/reject")
    def reject_task_action(
        task_id: str,
        approval_id: str,
        payload: ApprovalActionInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status is not TaskStatus.WAITING_FOR_APPROVAL:
            raise HTTPException(status_code=409, detail="Task is not waiting for approval")
        record = request.app.state.approvals.get(approval_id, owner_id=user.user_id)
        if record is None or record.task_id != task_id:
            raise HTTPException(status_code=404, detail="Approval not found")
        if task.version != payload.expected_version:
            raise HTTPException(status_code=409, detail="Task version conflict")
        checkpoint_store = request.app.state.checkpoints
        if checkpoint_store is None:
            raise HTTPException(status_code=503, detail="Encrypted checkpoint key is not configured")
        checkpoint = checkpoint_store.load(task_id, owner_id=user.user_id)
        if checkpoint is None:
            raise HTTPException(status_code=409, detail="Pending action checkpoint is unavailable")
        matches = [
            call for message in checkpoint.messages for call in message.tool_calls
            if call.call_id == record.call_id
        ]
        if len(matches) != 1:
            raise HTTPException(status_code=409, detail="Pending tool call is missing or duplicated")
        call = matches[0]
        if not request.app.state.approvals.matches_call(
            record, tool_name=call.name, call_id=call.call_id,
            arguments=dict(call.arguments),
        ):
            raise HTTPException(status_code=409, detail="Pending action integrity check failed")
        try:
            rejection_result = request.app.state.approvals.reject_and_cancel(
                approval_id,
                task_id=task_id,
                owner_id=user.user_id,
                expected_task_version=payload.expected_version,
                tool_name=call.name,
                call_id=call.call_id,
                arguments=dict(call.arguments),
            )
            if rejection_result is None:
                raise HTTPException(status_code=409, detail="Approval is no longer pending")
            _, updated = rejection_result
        except TaskVersionConflict:
            raise HTTPException(status_code=409, detail="Task version conflict") from None
        except InvalidTaskTransition:
            raise HTTPException(status_code=409, detail="Task cannot be cancelled") from None
        if updated is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return {"approval_id": approval_id, "status": "rejected", "task": _task_payload(updated)}

    @app.post("/v1/tasks/{task_id}/resume")
    def resume_task(
        task_id: str,
        payload: ResumeTaskInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        task = request.app.state.tasks.get(task_id, owner_id=user.user_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if task.status not in {TaskStatus.PAUSED, TaskStatus.WAITING_FOR_RESOURCE}:
            raise HTTPException(
                status_code=409,
                detail="Only paused or resource-waiting tasks can be resumed here",
            )
        try:
            updated = request.app.state.tasks.transition(
                task_id,
                TaskStatus.QUEUED,
                owner_id=user.user_id,
                expected_version=payload.expected_version,
                reason="task resumed by owner",
            )
        except TaskVersionConflict:
            raise HTTPException(status_code=409, detail="Task version conflict") from None
        except InvalidTaskTransition:
            raise HTTPException(status_code=409, detail="Task cannot be resumed") from None
        if updated is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return _task_payload(updated)

    @app.post("/v1/tasks/{task_id}/cancel")
    def cancel_task(
        task_id: str,
        payload: CancelTaskInput,
        request: Request,
        identity: tuple[UserRecord, SessionRecord] = Depends(require_identity),
    ):
        user, _ = identity
        try:
            task = request.app.state.approvals.cancel_task_and_revoke(
                task_id,
                owner_id=user.user_id,
                expected_task_version=payload.expected_version,
            )
        except TaskVersionConflict:
            raise HTTPException(status_code=409, detail="Task version conflict") from None
        except InvalidTaskTransition:
            raise HTTPException(status_code=409, detail="Task cannot be cancelled in its current state") from None
        if task is None:
            raise HTTPException(status_code=404, detail="Task not found")
        return _task_payload(task)

    return app


app = create_app()

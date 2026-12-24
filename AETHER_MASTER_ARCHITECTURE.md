# AETHER — Master Architecture
**Status:** Initial architecture baseline  
**Repository:** `Nexora-Apparel/AETHER`  
**Architecture version:** 0.1.0  
**Last updated:** 2026-12-24

## 1. Product definition

AETHER is an open-source, general-purpose personal AI agent platform. It accepts goals in natural language, decomposes them into plans, selects appropriate models and tools, executes authorized actions, verifies results, and preserves useful task state across sessions.

AETHER is not a single model and is not defined by a claim that it is universally more capable than any commercial assistant. Its capability comes from the coordinated system: model routing, planning, tool execution, memory, verification, security, and a usable client.

### Product principles
1. **Outcome-oriented:** complete tasks, not merely describe how a user could complete them.
2. **Persistent:** maintain resumable task state and user-approved long-term memory.
3. **Verifiable:** distinguish attempted actions from confirmed outcomes; test outputs where possible.
4. **Model-agnostic:** route work to models according to quality, latency, availability, privacy, and cost.
5. **Cost-aware:** prioritize free/open-source components and make inference and hosting costs visible.
6. **Secure by default:** isolate secrets and private data; apply least privilege and auditable authorization.
7. **Recoverable:** retry transient failures, re-plan when appropriate, and preserve checkpoints.
8. **Portable:** keep the core backend independent of any one cloud vendor or Android device.

## 2. Scope and non-goals

### Initial scope
- Conversational task intake and clarification only when essential information is missing.
- Planning and multi-step execution with durable state.
- Model/provider routing and tool calling.
- Research and source-backed summaries.
- Controlled browser automation.
- Coding assistance in isolated workspaces, with tests and diffs.
- User-authorized file operations.
- Persistent memory with user controls.
- Encrypted personal vault for files and secrets.
- Android-first client for task creation, monitoring, approvals, and results.
- Observability, evaluations, audit records, and cost controls.

### Non-goals for the first release
- Training a frontier foundation model from scratch.
- Promising unlimited free inference or always-on free hosting.
- Running large language models locally on the initial Android control device.
- Unrestricted access to a user's device, accounts, or filesystem.
- Autonomous financial transactions, credential disclosure, destructive operations, or external communications without the required authorization.
- Mixing AETHER's business logic with VELTRIX AI ANALYST, PUNTER AI, or VELTRIX Multi-Agent Crypto.

## 3. System context and high-level architecture

The Android app is the initial control surface. The backend owns orchestration, durable task state, model access, policy enforcement, and tool execution. Model providers and external tools are replaceable adapters.

```mermaid
flowchart TB
    U[User] --> APP[Android Client]
    APP --> API[FastAPI API]
    API --> AUTH[Authentication and Session]
    API --> CORE[AETHER Core]
    CORE --> POLICY[Policy and Authorization]
    CORE --> PLAN[Planner and Task Graph]
    PLAN --> ROUTER[Model Router]
    ROUTER --> MODELS[Model Providers]
    PLAN --> TOOLS[Tool Registry]
    TOOLS --> BROWSER[Browser Adapter]
    TOOLS --> CODE[Isolated Coding Workspace]
    TOOLS --> FILES[File Operations]
    CORE --> MEMORY[Memory Service]
    CORE --> VERIFY[Verification and Recovery]
    API --> DB[(PostgreSQL)]
    MEMORY --> DB
    VERIFY --> AUDIT[Audit and Telemetry]
    VAULT[Encrypted Vault] --> API
```

### Logical modules
| Module | Responsibility |
|---|---|
| API Gateway | Versioned HTTP API, request validation, streaming responses |
| Identity | User accounts, sessions, device registration, recovery |
| AETHER Core | Owns task lifecycle and coordinates modules |
| Planner | Converts goals into dependency-aware task graphs |
| Model Router | Selects provider/model using capability and cost policies |
| Tool Registry | Defines tool schemas, permissions, timeouts, and adapters |
| Execution Runtime | Runs tools and isolated coding jobs |
| Memory | Stores user-approved facts, summaries, and retrieval metadata |
| Vault | Encrypts private files and secrets with envelope encryption |
| Verifier | Checks outputs, tests code, validates action outcomes |
| Recovery | Retry, checkpoint, re-plan, compensate, or stop safely |
| Audit | Append-only record of decisions, tool calls, approvals, and results |
| Android Client | Chat, task timeline, approvals, settings, vault interface |

## 4. Deployment topology and technology baseline

### Initial baseline
- **Backend:** Python 3.11+ and FastAPI.
- **Validation:** Pydantic.
- **Orchestration:** LangGraph may be used behind an internal orchestration interface after a small proof of concept confirms persistence and recovery behavior.
- **Database:** PostgreSQL. Use migrations from the first schema.
- **Background execution:** start with a PostgreSQL-backed task queue/worker design; add Redis only when measured concurrency or latency requires it.
- **Android:** Kotlin, Jetpack Compose, Android Keystore, Room for local cache, WorkManager for resumable client work.
- **API contract:** OpenAPI-generated client models where practical.
- **Testing:** pytest, static typing/linting, Android unit tests, integration tests, and end-to-end scenarios.
- **Packaging:** Docker-compatible backend for portability; deployment-specific manifests are added only after a target host is selected.

These are candidate defaults, not immutable dependencies. Each dependency must be checked for current maintenance, license, security posture, resource requirements, and compatibility before adoption.

### Cost and device constraints
The initial Android phone is a client/controller, not the primary inference server. Large models require memory and compute that a low-resource phone may not provide. Local inference is an optional experiment using small quantized models only after device benchmarking.

The system must support:
- Hosted model APIs with free quotas where available.
- User-supplied provider credentials stored only as secrets.
- Optional local model endpoints.
- Provider outage fallback where an equivalent permitted model exists.
- Per-task and per-user token, latency, and estimated-cost budgets.

No component may assume that model weights being open source means inference is free. Hosting, bandwidth, storage, and electricity remain real costs.

## 5. Agent lifecycle and execution loop

Every task has a durable ID and explicit state.

### Task states
`queued → planning → awaiting_authorization → running → verifying → completed`

Additional terminal or recovery states:
- `needs_input`
- `paused`
- `retry_wait`
- `failed`
- `cancelled`

A task may transition only through validated state transitions. State changes and tool outcomes are persisted before the next irreversible step.

### Execution algorithm
1. Authenticate the user and validate the request.
2. Load applicable preferences, memory, task history, and permissions.
3. Classify the task and identify required capabilities.
4. Build a plan with explicit steps, dependencies, expected outputs, and risk levels.
5. Estimate model/tool cost, timeouts, and resource requirements.
6. Check policy and authorization requirements before execution.
7. Execute one bounded step at a time; persist inputs, outputs, and checkpoints.
8. Verify each important result independently where possible.
9. On failure, classify the error as transient, configuration, capability, policy, or data failure.
10. Retry only when safe; otherwise re-plan, request essential input, or stop with a precise blocker.
11. Produce a result that separates completed work, partial work, and unverified claims.
12. Store only useful, permitted memory and append an audit event.

### Planning requirements
Plans must be structured data, not free-form prose alone. Each step includes:
- Stable step ID and dependencies.
- Action/tool name and validated arguments.
- Required permissions.
- Expected output schema.
- Timeout and retry policy.
- Idempotency strategy.
- Verification procedure.
- Whether human authorization is required.

## 6. Model registry and routing

AETHER must not be hard-wired to one model vendor.

### Model registry fields
- Provider and model identifier.
- Capability tags: general reasoning, coding, vision, embeddings, speech, reranking.
- Context window and supported modalities.
- Tool-calling and structured-output support.
- License and deployment type (hosted, self-hosted, local).
- Pricing or quota metadata, if known.
- Availability, latency observations, and last health check.
- Data handling/privacy classification.
- Quality benchmark results and evaluation date.

### Routing policy
Select a model using:
1. Task capability requirements.
2. Evaluation quality for that task category.
3. Privacy and data residency constraints.
4. User-selected provider restrictions.
5. Availability and latency.
6. Token/context requirements.
7. Cost budget.

Fallback must not silently send private content to a provider with a different privacy classification. If no eligible provider is available, explain the limitation and preserve the task for later.

### Candidate research list
Candidates for evaluation, not pre-approved dependencies:
- Qwen model families for general and coding workloads.
- OpenHands and its Software Agent SDK for software-engineering workflows.
- LangGraph for durable orchestration.
- Browser Use for browser automation.
- Aider for coding workflows.
- llama.cpp for local quantized inference experiments.

Before integration, record the exact repository, release/commit, license, model license, hardware requirements, security considerations, and reproducible evaluation results in `docs/DEPENDENCY_REVIEW.md`.

## 7. Tool and execution architecture

Every tool is registered through a common interface with:
- Unique name and version.
- JSON input/output schema.
- Capability and permission declarations.
- Risk classification.
- Timeout, retry, and idempotency configuration.
- Execution adapter.
- Verification method.
- Audit metadata.

### Initial tool categories
- Read-only research and retrieval.
- Browser navigation and form interaction.
- File read/write within explicitly granted workspaces.
- Coding workspace operations.
- Test/build execution in a sandbox.
- Android-side intents only through explicit client capabilities and platform permissions.

### Sandboxing
Untrusted code and downloaded artifacts must run outside the API process in an isolated workspace. Apply CPU, memory, disk, network, and time limits. Default network access is denied; allowlist destinations only when required. Never mount the vault, application secrets, or host credentials into a coding sandbox.

Browser sessions use isolated profiles and scoped credentials. Do not expose cookies, tokens, or raw authentication state to model prompts.

## 8. Authorization and safety model

AETHER should execute routine, legitimate tasks with minimal friction while maintaining enforceable controls for sensitive operations. A model-generated plan is never itself authorization.

### Risk tiers
| Tier | Examples | Control |
|---|---|---|
| Low | Read public information, summarize, draft, inspect user-provided files | Execute within granted scope |
| Moderate | Modify files in a task workspace, submit non-public test forms | Scope check, checkpoint, undo strategy |
| High | Send messages, publish content, change account settings, access sensitive records | Explicit user confirmation immediately before action |
| Critical | Spend/transfer money, delete important data, expose credentials, alter security settings | Strong confirmation, narrow scope, and where appropriate re-authentication |

The policy engine must enforce:
- Least privilege and scoped, revocable grants.
- Explicit confirmation for high-impact external side effects.
- No credential or secret disclosure to model context unless specifically necessary and permitted.
- No bypass of authentication, access controls, or platform safeguards.
- Cancellation and emergency stop.
- Immutable audit trail for sensitive actions.

## 9. Memory architecture

Memory is distinct from the encrypted vault.

### Memory classes
1. **Working memory:** current task context; short-lived.
2. **Episodic memory:** task summaries, decisions, and outcomes.
3. **Semantic memory:** user-approved stable preferences and facts.
4. **Procedural memory:** reusable workflows and tool instructions.
5. **Retrieval index:** embeddings and metadata pointing to permitted source records.

Every memory record includes owner, source, creation time, sensitivity, retention policy, and provenance. The initial SQLite implementation encrypts payloads with AES-256-GCM and binds owner, kind, sensitivity, model-sharing consent, retention, and version metadata as authenticated data. Memory retrieval is owner-scoped and permission-filtered before it reaches a model. The worker includes only records explicitly marked `share_with_model`, and then only when the record's sensitivity is permitted by the task classification.

Authenticated create, list, read, update, and delete endpoints are implemented with optimistic version checks and optional retention expiry. Model sharing is disabled by default. Users must be able to inspect, correct, export, and delete memory. Do not store passwords, API secrets, payment credentials, or private keys as ordinary memory.

## 10. Secure personal vault

The vault stores private files and secrets separately from conversational memory and ordinary task artifacts.

### Cryptographic design
- Use a vetted authenticated-encryption library; do not invent cryptography.
- Envelope encryption: a random data-encryption key (DEK) encrypts each object; a key-encryption key (KEK) protects the DEK.
- Prefer a user-controlled key or a platform KMS/keystore-backed KEK depending on deployment.
- Use unique nonces as required by the selected AEAD algorithm.
- Store encryption metadata and version identifiers with each encrypted object.
- Keep KEKs, recovery material, and provider credentials out of the database and source repository.
- Support key rotation and re-encryption procedures.

### Authentication and recovery
- Use modern password hashing (Argon2id where supported) for password verifiers.
- Use short-lived access tokens and rotating refresh sessions.
- Offer recovery codes or another carefully designed recovery mechanism.
- Explain the trade-off: end-to-end encryption with user-held keys can make provider-assisted recovery impossible if all recovery material is lost.
- Never promise recovery of data when the decryption key is irretrievably lost.

### Vault controls
- Per-object authorization and audit history.
- Upload/download size limits and content validation.
- Malware scanning where practical before opening untrusted files.
- Encrypted backups with tested restore procedures.
- No public object URLs by default.
- No secrets in logs, crash reports, analytics, or model prompts.

## 11. Android client

The Android app is the user's control plane, not a privileged hidden remote-control agent.

### Initial screens
- Chat/task composer.
- Active task timeline with step status.
- Approval inbox for actions requiring confirmation.
- Task history and results.
- Model/provider and cost settings.
- Memory review and controls.
- Encrypted vault browser.
- Security, sessions, and recovery settings.

### Client requirements
- Kotlin + Jetpack Compose.
- TLS-only API communication.
- Android Keystore for device-bound secrets.
- Room for non-sensitive cache and resumable UI state.
- WorkManager for reliable background synchronization, not for bypassing Android background limits.
- Clear disclosure and runtime permissions for camera, microphone, files, notifications, and other device capabilities.
- Offline queue for user-created tasks and metadata; actual remote execution requires connectivity.
- Accessibility and battery-aware behavior.

## 12. API outline

Implemented local API surface (all task/result/approval routes require an authenticated owner session):
- `POST /v1/auth/bootstrap` — one-time first account creation.
- `POST /v1/auth/login`, `POST /v1/auth/refresh`, `POST /v1/auth/logout`.
- `POST /v1/auth/recovery-codes`, `POST /v1/auth/recover`.
- `POST /v1/tasks`, `GET /v1/tasks`, `GET /v1/tasks/{task_id}`.
- `POST /v1/tasks/{task_id}/cancel`, `POST /v1/tasks/{task_id}/resume`.
- `GET /v1/tasks/{task_id}/events` — owner-scoped paginated task timeline.
- `GET /v1/tasks/{task_id}/approvals`.
- `POST /v1/tasks/{task_id}/approvals/{approval_id}/approve` and `/reject`.
- `GET /v1/tasks/{task_id}/result` — completed result from the owner's encrypted checkpoint.
- Authenticated paginated event polling, bounded SSE streaming, encrypted owner-scoped memory CRUD, and a same-origin phone-first installable PWA control panel are implemented. The service worker caches static UI assets only and bypasses all API data. Native Android app, encrypted vault, and upload endpoints remain planned.

All endpoints require ownership checks, schema validation, rate limiting, and audit events. Streaming uses authenticated, resumable task event delivery; do not place long-running work inside a single HTTP request.

## 13. Persistence model (initial entities)

- `users`
- `auth_sessions`
- `devices`
- `tasks`
- `task_steps`
- `task_events`
- `approvals`
- `model_providers`
- `model_registry`
- `tool_registry`
- `memory_records`
- `vault_objects`
- `vault_key_metadata`
- `audit_events`
- `usage_records`

Use UUID identifiers, UTC timestamps, explicit ownership foreign keys, indexes for task state and user retrieval, and migrations. Avoid storing raw secrets in these tables. Define retention and deletion semantics before production.

## 14. Reliability, recovery, and observability

### Reliability
- Idempotency keys for retriable external operations.
- Durable task and step checkpoints.
- Bounded exponential backoff with jitter for transient failures.
- Circuit breakers and provider health checks.
- Dead-letter handling for exhausted jobs.
- Compensation plans for workflows that partially mutate external state.
- Graceful cancellation and shutdown.
- Database backups and restore drills.

### Observability
Record structured logs, metrics, and traces with correlation IDs. Capture model/provider, latency, token usage, estimated cost, tool name, outcome, retry count, and verification result. Redact secrets and sensitive payloads by default.

### Self-correction limits
The agent may inspect errors, adjust its plan, and retry safe operations. It may not modify its own production permissions, disable policy enforcement, alter audit history, or grant itself new access. Code changes proposed by the coding agent must pass tests and review gates before deployment.

## 15. Testing and evaluation

### Required test layers
- Unit tests for state transitions, policy decisions, routing, and encryption metadata.
- Integration tests for database, model adapters, and tool adapters.
- Contract tests for API and tool schemas.
- Security tests for authentication, authorization, tenant isolation, secret leakage, and prompt injection.
- Sandbox escape and resource-limit tests.
- Android offline/resume and session-expiry tests.
- End-to-end task scenarios with deterministic fixtures.

### Evaluation metrics
- Task completion rate with independently checked outcomes.
- Tool-call correctness and schema validity.
- Verification pass rate.
- Recovery success after injected failures.
- Unauthorized-action prevention rate.
- Secret leakage incidents (target: zero).
- Cost and latency per task category.
- Human intervention frequency and reasons.

Maintain a versioned benchmark set. Do not claim capability improvements without comparable evaluation runs.

## 16. Repository structure target

```text
AETHER/
├── README.md
├── AETHER_MASTER_ARCHITECTURE.md
├── LICENSE
├── .gitignore
├── .env.example
├── pyproject.toml
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── identity/
│   │   ├── orchestration/
│   │   ├── planning/
│   │   ├── models/
│   │   ├── tools/
│   │   ├── execution/
│   │   ├── memory/
│   │   ├── vault/
│   │   ├── verification/
│   │   ├── audit/
│   │   └── persistence/
│   └── tests/
├── android/
│   └── app/
├── docs/
│   ├── DEPENDENCY_REVIEW.md
│   ├── SECURITY_MODEL.md
│   ├── API_CONTRACT.md
│   └── ADR/
├── infra/
└── scripts/
```

This is the target structure, not a requirement to create every directory before it is needed. Keep the first backend as a modular monolith: one deployable application with clear internal module boundaries. Split services only when measured operational needs justify it.

## 17. Delivery roadmap and acceptance gates

### Phase 0 — Research and threat model
- Evaluate candidate models, agent frameworks, browser tools, licenses, and compute requirements.
- Document threat model, data classification, and deployment cost assumptions.
- Decide the first supported inference path.

**Gate:** reviewed dependency matrix, threat model, and reproducible cost/latency baseline.

### Phase 1 — Core task runtime
- FastAPI application, PostgreSQL schema, authentication foundation.
- Durable task lifecycle, planner interface, model adapter interface.
- Structured events, cancellation, checkpoints, and basic task UI contract.

**Gate:** tasks survive backend restart; state transitions and ownership tests pass.

### Phase 2 — Model and tool orchestration
- Model registry/router, tool registry, read-only research tool.
- Sandboxed coding workspace and test runner.
- Independent verification and bounded recovery.

**Gate:** benchmark tasks complete with traceable tool calls and no cross-user access.

### Phase 3 — Memory and vault
- User-controlled memory lifecycle.
- Envelope-encrypted vault, key rotation, recovery design, backup/restore.
- Secret redaction and security tests.

**Gate:** security review and restore drill pass before real private data is stored.

### Phase 4 — Android control client
- Login, task creation, task timeline, approvals, history.
- Secure session handling, offline queue, vault UI.

**Gate:** end-to-end Android-to-backend flows work under network interruption.

### Phase 5 — Expanded autonomy
- Browser automation, additional model modalities, workflow templates.
- More robust multi-agent delegation only where it improves measured outcomes.
- Community contribution process and release automation.

**Gate:** reliability, safety, cost, and capability targets are met on a published evaluation set.

## 18. Public repository and contribution rules

- Never commit `.env`, tokens, passwords, private keys, certificates, production database dumps, vault contents, or personal files.
- Keep `.env.example` limited to placeholder values.
- Review every dependency's license; the repository's MIT license does not relicense third-party components or model weights.
- Use issues and pull requests for public contributions.
- Require tests, security review, and documented behavior changes for sensitive modules.
- Do not publish real user data in fixtures, screenshots, logs, or issue reports.
- Report vulnerabilities privately through the repository's configured security contact once established.

## 19. Immediate engineering sequence

1. Harden repository ignore rules and add a safe environment template.
2. Create dependency and threat-model review documents.
3. Scaffold the backend modular monolith and test configuration.
4. Define task/event schemas and state-machine tests.
5. Implement the model adapter contract before selecting a permanent provider.
6. Add the first read-only tool and end-to-end task test.
7. Design vault cryptography and recovery before accepting private uploads.

**Current implementation status:** AETHER has a working local FastAPI + SQLite development backend, a deterministic mock-provider worker entry point, an authenticated task lifecycle, encrypted checkpoints, persistent exact-call approvals, and owner-scoped result retrieval. This is an early development build, not a production-ready or hosted service.

## 20. Current implementation snapshot (2026-12-24)

Committed backend foundations:

- `backend/app/models/contracts.py`, `registry.py`, `router.py`, `openrouter.py`, `mock_provider.py`, and `openai_compatible.py`: provider-neutral model contracts, request-level data classification, live OpenRouter free-quota checks, fail-closed model routing, deterministic offline mock inference, and a standard-library OpenAI-compatible Chat Completions adapter.
- Model requests default to `confidential` data classification; the router checks the request classification against each provider model's accepted data classes. Public-only hosted free endpoints reject default personal-assistant requests. The hosted adapter is not enabled by the default app.
- `backend/app/orchestration/agent_loop.py`: bounded provider-neutral model/tool loop with validated tool calls, structured conversation history, turn/tool limits, persistent approval stops, and exact-call resumption.
- `backend/app/orchestration/serialization.py` and `checkpoints.py`: bounded conversation serialization and typed checkpoint facade.
- `backend/app/persistence/sqlite_tasks.py`: owner-scoped task/event persistence, optimistic concurrency, atomic worker leases, heartbeats, expired-lease recovery, and cancellation invalidation. Single-instance local SQLite only.
- `backend/app/persistence/sqlite_checkpoints.py`: owner-scoped AES-256-GCM encrypted checkpoints with authenticated task/owner/version metadata and optimistic version checks. Key rotation and recovery are outstanding.
- `backend/app/persistence/sqlite_approvals.py`: persistent approvals bound to owner, task, tool, provider call ID, canonical argument digest, and expiry; atomic one-time consumption.
- `backend/app/persistence/sqlite_users.py`, `sqlite_sessions.py`, and `backend/app/identity/`: local accounts, scrypt password verifiers, throttling, one-time recovery codes, hashed opaque sessions, rotation, and revocation.
- `backend/app/api/app.py`: authenticated account, task, approval/rejection, resume, cancel, and completed-result endpoints. Results and approval arguments are read from the owner's encrypted checkpoint.
- `backend/app/tools/policy.py` and `tools/registry.py`: fail-closed authorization, Pydantic JSON-schema dispatch, and trusted registered handlers. Write-capable handlers must accept a task-scoped opaque idempotency key. This is not an OS/container sandbox.
- `backend/app/tools/builtin.py`: offline read-only calculator, UTC clock, and text-statistics tools; calculator expressions are AST-whitelisted and never evaluated as Python code.
- `backend/app/tasks/worker.py`, `agent_handler.py`, and `factory.py`: lease-aware asynchronous worker, bounded model-loop adapter, per-step encrypted checkpoint persistence, deterministic mock-worker factory, provider-injected worker composition, and an optional public-only OpenRouter free worker. `backend/app/api/openrouter_app.py` and `scripts/run_local_openrouter_worker.sh` provide environment-configured ASGI startup.
- `backend/app/api/mock_app.py` and `scripts/run_local_mock_worker.sh`: explicit local mock-worker ASGI app with FastAPI startup/shutdown lifecycle, loopback-only binding, no API key, and no external prompt transmission. It returns a fixed mock answer, not real reasoning.
- `backend/tests/` and `.github/workflows/python-tests.yml`: automated compile, shell syntax, and unit/integration checks.

The ordinary `backend.app.api.app:app` entry point does not start a worker by default. The local mock app explicitly injects one. No hosted inference, production database, Android app, encrypted personal vault, browser automation, isolated coding sandbox, or always-on hosting is delivered.

**Latest verified CI:** GitHub Actions run [51614395166](https://github.com/Nexora-Apparel/AETHER/actions/runs/51614395166) completed successfully on Python 3.11. Backend compilation, packaged control-panel asset verification, shell and JavaScript syntax checks, and all **258 unit/integration tests** passed. Coverage includes live free-model quota checks, encrypted task instructions and memory, consent-aware context filtering, exact-call approvals and operation reconciliation, same-origin PWA delivery, and recovery-code display.

### Remaining engineering work

1. Add authenticated owner-scoped API endpoints and UI for listing and reconciling uncertain external operations; the encrypted ledger and safe repository-level reconciliation primitives are implemented.
2. Expand expired-approval recovery tests and add crash/restart integration coverage for the full worker lifecycle.
3. Wire the fail-closed model router and operator-verified free/local provider configuration into the production worker factory; do not enable paid inference.
4. Design a real isolated tool sandbox before registering browser, shell, or coding tools.
5. Add Android client only after the API contract stabilizes.
6. Plan key rotation, backup/restore, and user-controlled checkpoint recovery.

SQLite remains single-instance local storage. Worker lease recovery is at-least-once, not exactly-once. External writes require idempotency or reconciliation; sensitive actions remain approval-gated.

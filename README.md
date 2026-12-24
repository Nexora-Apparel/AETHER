# AETHER

A provider-neutral autonomous personal AI agent project built around durable task execution, controlled tools, model routing, verification, memory, and a secure Android-first control client.

**Repository:** [Nexora-Apparel/AETHER](https://github.com/Nexora-Apparel/AETHER)  
**Current stage:** early implementation; not production-ready.

## Current implementation

- Provider-neutral model contracts with request data classification defaulting to confidential.
- Cost-aware model registry that rejects paid, unknown-cost, unverified, and exhausted-quota models under the strict zero-budget policy.
- Deterministic mock provider for offline tests.
- Standard-library OpenAI-compatible Chat Completions adapter; localhost endpoints can run without an API key, while remote endpoints require one and remain subject to free-quota verification.
- FastAPI HTTP API for first-account bootstrap, login, session refresh/logout, recovery-code rotation/recovery, owner-scoped task create/list/read/cancel/resume, bounded task submission (5/minute and 10 active per owner), paginated task events, approval review, and completed-result retrieval.
- SQLite task/event repository for local single-instance development, with owner scoping, private database-file permissions, atomic worker leases, heartbeat, expiry recovery, and cancellation invalidation.
- Encrypted long-form task instructions (up to 16 KiB) stored separately from plaintext task-title metadata; tasks are held paused until encrypted input is safely persisted, then queued atomically through a guarded transition.
- Versioned scrypt password hashing and opaque session-token primitives.
- SQLite persistence for task events and hashed sessions, including atomic token rotation and revocation.
- Local account persistence with scrypt password verifiers, persistent login throttling, one-time recovery codes, and session invalidation on password recovery.
- Guarded task lifecycle state machine with event history and optimistic version checks.
- Fail-closed tool authorization policy and a deterministic in-process plan runner that requires explicit approval for non-read-only actions.
- Typed model tool registry with Pydantic argument validation and central authorization checks.
- Safe offline read-only tools for basic arithmetic, UTC time, and text statistics; the calculator uses a strict AST allowlist and cannot execute Python code.
- Bounded provider-neutral model/tool loop with structured conversation history, tool-call limits, approval stops, and normalized outcomes.
- Lease-aware asynchronous worker with heartbeats, stoppable polling, and cooperative cancellation on lease loss.
- Worker-to-agent adapter that resumes approved tool calls and persists encrypted task checkpoints.
- AES-256-GCM encrypted, owner-scoped checkpoint persistence with optimistic versioning and integrity checks, plus typed conversation serialization; key management remains operator-controlled.
- Persistent exact-call approval records with owner/task scoping, argument digests, expiry, and atomic one-time consumption.
- AES-256-GCM encrypted personal memory with semantic/episodic/procedural categories, owner-scoped CRUD, explicit model-sharing consent, sensitivity filtering, retention expiry, and authenticated version checks.
- Write-tool registration requires an idempotency contract and supplies an opaque task-scoped idempotency key to trusted handlers.
- Encrypted SQLite external-operation ledger with STARTED/SUCCEEDED/UNCERTAIN/RETRYABLE states, task-scoped idempotency, and replay protection; authenticated owner-scoped inspection and explicit reconciliation endpoints require exact checkpoint-call matching and the current task version.
- Fail-closed model router with live OpenRouter free-quota verification, serialized quota reservation/dispatch, and no paid fallback.
- Pinned OpenRouter free-model worker factory; remote free endpoints accept public-classified tasks only, while task data classification defaults to confidential and is persisted.
- Authenticated task approval, rejection, and safe requeue endpoints that verify the encrypted pending action before approval.
- Provider-injected worker factory for local or verified model adapters, plus a phone-first local mock-worker launcher (`scripts/run_local_mock_worker.sh`) and optional public-only OpenRouter free-worker launcher (`scripts/run_local_openrouter_worker.sh`). The mock is deterministic, not real model inference.
- Same-origin phone-first web control panel for account bootstrap/login, task creation and lifecycle, exact tool approvals, operation reconciliation, and encrypted memory CRUD; installable PWA shell caches static UI only and never caches API or personal data.
- Automated Python compile and unit-test workflow.

The task API accepts a short title plus an optional 16 KiB instruction body. Full instructions are AES-256-GCM encrypted and saved before the task enters the queue; a missing or invalid encrypted input cannot silently degrade into title-only execution. The FastAPI application now serves a phone-first control panel at `/` alongside the authenticated API. The installable PWA shell caches only static UI assets; task, account, and memory API responses are never cached. First-account setup displays one-time recovery codes before login. The panel supports task execution controls, approvals, operation reconciliation, and memory management. The FastAPI application supports authenticated task execution through an explicitly injected worker, owner-scoped encrypted result retrieval, and exact-call approval/rejection/requeue. The included local mock-worker ASGI entry point runs a deterministic end-to-end smoke test; it is not real model inference. The API includes authenticated paginated task-event polling and bounded SSE streaming with session revalidation and terminal-event signaling. External operation recovery supports owner-scoped inspection and explicit success/not-executed reconciliation, with encrypted results and optimistic task-version checks. Memory CRUD is available through authenticated endpoints; the agent worker injects only explicitly shared memories whose sensitivity is permitted by the task's data classification. Memory content and security-sensitive sharing metadata are authenticated-encrypted at rest. The default API entry point deliberately does not start a worker unless one is injected. Per-step encrypted checkpointing and the injected FastAPI worker lifecycle are implemented. The provider-injected factory registers three offline read-only utilities by default. An optional OpenRouter worker factory is available for pinned `:free` models; it requires `OPENROUTER_API_KEY` and explicitly public-classified tasks. Key rotation, checkpoint-key recovery, production worker supervision, and managed-service integration remain outstanding. The in-process tool runtime and model tool registry are not OS/container sandboxes and must only host trusted registered functions. Production database integration, native OpenAI/Anthropic/Gemini adapters, Android application, encrypted vault, and isolated tool execution sandbox are **not implemented yet**. SQLite stores users, login/recovery throttles, recovery-code digests, sessions, tasks, and task events for local single-instance development only.

## Hard operating constraint: ₦0

AETHER's default development and test path must not require paid subscriptions, paid APIs, paid hosting, or paid storage. No automatic paid fallback is allowed. A free tier must be verified and have known remaining quota before the model router can select it. Open-source software does not make compute, bandwidth, storage, or electricity free.

See [Zero-Budget Operating Plan](docs/ZERO_BUDGET_OPERATING_PLAN.md).

## Architecture and security

- [Master architecture](AETHER_MASTER_ARCHITECTURE.md)
- [Dependency and model research](docs/DEPENDENCY_REVIEW.md)
- [Security model](docs/SECURITY_MODEL.md)
- [Zero-budget operating plan](docs/ZERO_BUDGET_OPERATING_PLAN.md)
- [Free inference provider assessment](docs/PROVIDER_SELECTION.md)
- [Local development guide (including Android Termux)](docs/LOCAL_DEVELOPMENT.md)
- [HTTP API reference](docs/API.md)
- [Current capabilities and limitations](docs/CURRENT_CAPABILITIES.md)

## Run AETHER from an Android browser (no Termux)

A private GitHub Codespaces configuration is included for phone-first testing.
It installs the Python dependencies, creates private local-only bootstrap and
encryption credentials, starts the deterministic mock worker, and forwards
the control panel on port 8000. The first-account bootstrap token is prefilled
in the browser through a setup endpoint that exists only in the mock app and
only when `AETHER_CODESPACES_SETUP=1` is configured. Keep the forwarded port
**Private**; never change it to Public.

1. Open [Create an AETHER Codespace](https://github.com/codespaces/new?repo=Nexora-Apparel%2FAETHER&ref=main).
2. Keep the default 2-core machine (do not select a larger machine).
3. Create the Codespace and wait for the setup to finish.
4. The control panel should open automatically on port 8000. Create the first
   account with your email and a password of at least 12 characters; the
   bootstrap token is filled automatically.
5. Save the recovery codes displayed after account creation.

This Codespaces configuration uses the deterministic mock provider. It tests
the application workflow and task persistence, but it does **not** provide
real model inference. It is not an always-on hosting deployment. GitHub Free
personal accounts currently include 120 compute core-hours and 15 GB-month of
storage. A 2-core machine consumes two core-hours per active hour. Stop the
Codespace when finished; storage can still count while it exists. Usage is
blocked after the included quota if no payment method is configured. Codespaces
billing can differ for organization-owned repositories; check the repository
owner's Codespaces policy before creating one.

See [GitHub Codespaces billing](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces)
for current limits and billing rules.

## Run the local API

Follow [the local development guide](docs/LOCAL_DEVELOPMENT.md). It uses a local SQLite database and the mock provider; no paid service or API key is required. The API binds to `127.0.0.1` by default and must not be exposed publicly.

## Run tests locally

Requires Python 3.11 or newer. Install the small API/test dependencies with `python -m pip install -e '.[dev]'` before running tests.

```bash
python -m compileall -q backend
python -m unittest discover -s backend/tests -v
```

GitHub Actions runs the same checks on pushes and pull requests to `main`.

## Design principles

- Modular monolith; do not split services prematurely.
- Provider-neutral interfaces; no single-vendor lock-in.
- Least-privilege tool access and explicit approval for high-impact actions.
- Durable, resumable task state.
- Independent verification and bounded recovery.
- Private data and credentials excluded from source control.
- Honest reporting of costs, quotas, and unimplemented capabilities.

## Contributions

Issues and pull requests are welcome. Review the architecture and security documents before changing execution, authentication, memory, or vault components.

Never submit real API keys, passwords, private keys, vault contents, production logs, or personal data in issues or pull requests.

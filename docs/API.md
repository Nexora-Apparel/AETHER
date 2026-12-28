# AETHER HTTP API

The development API is intended for a local, single-instance deployment. The
default listener binds to `127.0.0.1`; do not expose it directly to the public
internet. All endpoints except `/healthz` and the first-account bootstrap
require a bearer session.

## Browser control panel

The same-origin phone-first control panel is served at `GET /`; static assets
are under `/static/`, and `GET /sw.js` serves the root-scoped service worker.
The installable PWA caches only the static interface shell. It bypasses all
`/v1/` routes and never caches API responses, task content, account data, or
memory. The backend must remain running for authenticated operations.

## Authentication

| Method and path | Purpose |
|---|---|
| `POST /v1/auth/bootstrap` | Create the first account; requires `X-Aether-Bootstrap-Token`. |
| `POST /v1/auth/login` | Verify credentials and issue a 12-hour bearer session. |
| `POST /v1/auth/refresh` | Rotate the current session token; the predecessor is invalidated. |
| `POST /v1/auth/logout` | Revoke the current session. |
| `POST /v1/auth/recovery-codes` | Issue a fresh one-time recovery-code set. |
| `POST /v1/auth/recover` | Reset a password with a recovery code and revoke sessions. |

Bootstrap and recovery passwords must contain at least 12 characters. Save
recovery codes offline; they are returned only once.

## Tasks

| Method and path | Purpose |
|---|---|
| `POST /v1/tasks` | Create a task with a title, optional encrypted `instruction` (up to 16 KiB), and optional `data_class` (`public`, `internal`, or `confidential`; default `confidential`). |
| `GET /v1/tasks?limit=50&offset=0` | List the authenticated owner's tasks. |
| `GET /v1/tasks/{task_id}` | Read one task and its status history. |\n| `GET /v1/tasks/{task_id}/result` | Read the encrypted-at-rest text artifact produced by the Cloudflare scheduled runner. |\n| `POST /v1/tasks/{task_id}/resume` | Requeue a paused or resource-waiting cloud task using `expected_version`. |\n| `POST /v1/tasks/{task_id}/cancel` | Cancel a cloud task using `expected_version`. |
| `POST /v1/tasks/{task_id}/cancel` | Cancel using `expected_version`; unconsumed approvals are revoked atomically. |
| `POST /v1/tasks/{task_id}/resume` | Requeue a paused or resource-waiting task using `expected_version`. |
| `GET /v1/tasks/{task_id}/result` | Retrieve the final assistant response for a succeeded task. |
| `GET /v1/tasks/{task_id}/events?after_index=0&limit=100` | Read paginated task events. |
| `GET /v1/tasks/{task_id}/events/stream?after_index=0` | Subscribe to bounded server-sent task events. |

Task creation is bounded per owner: at most 10 active tasks and 5 new tasks per
minute. Capacity/rate-limit rejection returns HTTP 429 with a `Retry-After`
header. State-changing requests require the current task `expected_version`;
stale versions return HTTP 409.

Task classification is persisted and survives database restarts. Explicit `public` classification is the user's opt-in to public-only hosted model routing; AETHER does not automatically inspect task text to verify that label. Do not label personal or confidential content as public. Secret-classified content is not accepted as model input. Existing databases are migrated with the conservative `confidential` default. The short task title remains plaintext list metadata; the optional full instruction is encrypted with AES-256-GCM in a separate owner-scoped table and is persisted before the task is moved from paused to queued. Supplying `instruction` requires `AETHER_CHECKPOINT_KEY`; if secure persistence is unavailable, the API rejects the request instead of queueing plaintext. The worker refuses title-only fallback if a task marked as requiring encrypted input has no instruction record.

The event cursor is a zero-based index. Use the response's `next_index` as the
next request's `after_index`. The SSE stream emits `task_event` records,
heartbeats, and a terminal `done` event. Streams are capped at five minutes
and revalidate the bearer session while connected.

## Tool approvals

| Method and path | Purpose |
|---|---|
| `GET /v1/tasks/{task_id}/approvals` | Review pending/approved tool actions and their exact arguments. |
| `POST /v1/tasks/{task_id}/approvals/{approval_id}/approve` | Approve the exact action and atomically requeue its task. |
| `POST /v1/tasks/{task_id}/approvals/{approval_id}/reject` | Reject the exact action and atomically cancel its task. |

Approval review and result retrieval require `AETHER_CHECKPOINT_KEY`. The API
decrypts the owner-scoped checkpoint and verifies the tool name, call ID, and
canonical argument digest before showing or approving an action. Approval
requests expire and can be consumed only once while the task is running.
Approval/rejection requests require `expected_version`.

Rejecting a required action cancels the task rather than silently continuing
without that action. A task with a pending approval cannot be resumed through
the generic resume endpoint.

## Personal memory

| Method and path | Purpose |
|---|---|
| `POST /v1/memory` | Save a user-approved semantic, episodic, or procedural memory. |
| `GET /v1/memory?limit=50&offset=0` | List the authenticated owner's non-expired memories. |
| `GET /v1/memory/{memory_id}` | Read one owner-scoped memory. |
| `PUT /v1/memory/{memory_id}` | Edit a memory using `expected_version` and an explicit retention choice. |
| `DELETE /v1/memory/{memory_id}?expected_version=0` | Delete a memory using optimistic version checking. |

All memory routes require authentication and `AETHER_CHECKPOINT_KEY`.
Payloads are encrypted with AES-256-GCM at rest. Model sharing is disabled by
default and requires explicit `share_with_model: true`. Even then, the worker
only retrieves memories whose sensitivity is allowed by the task's data
classification. Public tasks can receive public memories; internal tasks can
receive public and internal memories; confidential tasks can receive all
three classes. The OpenRouter remote adapter still accepts public tasks only.
Retention is optional on creation; updates require an explicit retention
choice so an edit cannot silently change the record's expiry policy. Expired
records are excluded from reads and can be purged.

## External operation reconciliation

| Method and path | Purpose |
|---|---|
| `GET /v1/tasks/{task_id}/operations` | Inspect the authenticated owner's external operations and their exact checkpointed tool arguments. |
| `POST /v1/tasks/{task_id}/operations/{idempotency_key}/reconcile-succeeded` | Confirm that an external action succeeded and store its verified result. |
| `POST /v1/tasks/{task_id}/operations/{idempotency_key}/reconcile-not-executed` | Confirm that an uncertain action did not execute, making its idempotency record retryable. |

Reconciliation requires the encrypted checkpoint key, exact match with the
pending checkpoint tool call, explicit confirmation, and the current task
version. The task must be paused or waiting for a resource. The operation
ledger stores result text encrypted at rest and never automatically retries
an uncertain external write. After reconciliation, the owner may resume the
task using the current task version. These endpoints are recovery controls,
not proof that an external provider actually performed the action; the owner
must verify the external outcome before confirming it.

## Worker lifecycle

`create_app(worker=...)` starts an explicitly injected worker during FastAPI
startup and requests cooperative shutdown during application teardown. The
default module-level API app does not inject a worker. The local mock-worker
entry point is `backend.app.api.mock_app:app`, launched with
`bash scripts/run_local_mock_worker.sh`; it uses a deterministic fixed-response
provider and is only an end-to-end smoke test, not real model inference. An
optional public-data-only OpenRouter worker is available through
`backend.app.api.openrouter_app:create_openrouter_app` with Uvicorn's
`--factory` option, or `bash scripts/run_local_openrouter_worker.sh`. It
requires `OPENROUTER_API_KEY`, `AETHER_CHECKPOINT_KEY`, and
`AETHER_BOOTSTRAP_TOKEN` in local environment configuration.

## Security and limits

- Every task, event, result, checkpoint, approval, operation, and memory lookup is owner-scoped.
- API task creation is rate/capacity bounded per owner. Memory access requires an encryption key, explicit model-sharing consent, and task-classification filtering.
- Tool approval is bound to exact canonical arguments and is atomically
  consumed once; changed arguments and replay attempts do not match.
- Write-capable tool handlers must accept a task-scoped idempotency context and
  forward its stable key to the downstream provider. The encrypted SQLite
  operation ledger and authenticated owner-scoped reconciliation endpoints are
  implemented; automatic verification against third-party providers is not.
- SQLite is for local single-instance development. Multi-instance operation
  requires a transactional shared database and separate review.
- The API does not provide a public deployment configuration, production
  worker supervision, or an isolated OS/container tool sandbox.


## Cloudflare scheduled task runner

The Cloudflare Worker uses a 15-minute UTC Cron Trigger to claim at most one D1 task per invocation. It decrypts the owner-scoped instruction only after a lease is acquired, asks Workers AI to produce a bounded text artifact, encrypts that artifact with AES-GCM, and only then marks the task succeeded. The result endpoint withholds stored output until the task is in the succeeded state. The lease is renewed every 30 seconds and the raw token is never logged.

The first cloud runner is intentionally text-artifact-only. It supports one registered, read-only calculator call and no other tools. A D1-backed safety budget allows at most five scheduled task attempts per UTC day; attempts that fail for resource reasons still consume a slot, so the cap cannot be bypassed by repeated retries. It cannot browse, read private files, execute code, send messages, make purchases, or deploy changes. Those actions are not implied by a task marked succeeded; success means only that AETHER produced and saved the requested text artifact. Resource failures move the task to waiting_for_resource; the owner can resume it after the resource is restored. No paid model fallback is configured. The Cron Trigger and migration 0008 are not live until the reviewed production deployment applies them.

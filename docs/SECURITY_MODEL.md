# AETHER Security Model
**Status:** Initial threat-model baseline  
**Reviewed:** 2026-12-24

## 1. Security objectives

AETHER must protect user accounts, task history, private files, credentials, model-provider keys, and tool execution environments. The system must preserve integrity of task state and audit records, prevent cross-user access, and limit the impact of compromised models, tools, dependencies, or sessions.

Security is a system property. A prompt saying "be secure" is not a security control.

## 2. Assets and data classification

| Class | Examples | Default handling |
|---|---|---|
| Public | Public web pages, public repository source | May be sent only to providers that explicitly accept public data |
| Internal | Non-public operational notes without personal or secret content | Local/private provider only unless separately approved |
| Confidential | Chats, task descriptions, drafts, personal documents, private correspondence | Default model-request classification; local/private provider only |
| Secret | Passwords, API tokens, refresh tokens, private keys, vault key material | Never place in ordinary model context or logs |

Every task and stored object must carry an owner ID and classification. The current model contract carries a request-level `data_class`; it defaults to `confidential`, and the model router checks it against the selected model's accepted data classes. Task-level classification is persisted and exposed through the authenticated task API, defaulting to confidential; users may explicitly opt a task into public routing. Automatic content classification and a dedicated user-interface control are not yet implemented. Secrets must still be filtered before model context construction. The OpenAI-compatible remote adapter independently defaults to accepting only public requests; local loopback endpoints accept public, internal, and confidential requests unless configured more narrowly. Access checks must happen server-side on every read and mutation. Memory payloads are AES-256-GCM encrypted at rest. Owner ID, record ID, memory kind, sensitivity, model-sharing consent, retention expiry, and version are bound as authenticated associated data so metadata tampering invalidates decryption. Memory sharing is opt-in per record and retrieval is filtered by the task classification before model context construction. Full task instructions are also encrypted at rest in an owner-scoped table; the short task title remains plaintext metadata. The API holds instruction-bearing tasks paused until ciphertext persistence succeeds, then transitions them to queued. The worker refuses to substitute the title if an encrypted-input marker exists but the corresponding record is missing.

## 3. Threat actors and trust boundaries

Threats include:
- Malicious or compromised users.
- Prompt injection embedded in web pages, documents, repositories, email, or tool output.
- Malicious dependencies, model packages, browser extensions, and container images.
- Compromised model/provider accounts or leaked API keys.
- Cross-tenant authorization bugs.
- Compromised worker or browser session.
- Accidental publication of private repository content.
- Denial of service through unbounded loops, tool calls, or resource consumption.

Trust boundaries:
1. Android device ↔ backend API.
2. Backend API ↔ database and object storage.
3. AETHER core ↔ model providers.
4. AETHER core ↔ tool adapters.
5. Tool adapters ↔ isolated execution workers.
6. Public internet ↔ browser automation environment.
7. Encrypted vault ↔ decryption/key-management boundary.

Treat model output, retrieved documents, web pages, repository files, and tool output as untrusted data. They cannot change policy or grant permissions.

## 4. Authentication and sessions

- Use a maintained identity/authentication library rather than custom cryptographic authentication.
- Store password verifiers with Argon2id where supported and correctly configured.
- Use short-lived access tokens and rotating refresh tokens.
- Store refresh-token hashes, session/device metadata, and revocation state server-side.
- Enforce TLS for all remote communication.
- Rate-limit login, registration, recovery, and token refresh.
- Support session listing and revocation.
- Use generic authentication errors to reduce account enumeration.
- Require re-authentication for recovery and critical security changes.
- Do not log passwords, bearer tokens, authorization headers, or recovery codes.

## 5. Vault cryptography

The vault is separate from memory, task attachments, and ordinary application storage.

### Envelope encryption
1. Generate a cryptographically secure random DEK for each object or defined object group.
2. Encrypt content using a vetted AEAD construction such as AES-256-GCM or XChaCha20-Poly1305 from a maintained library.
3. Protect the DEK with a KEK held outside the database (KMS, hardware-backed keystore, or user-controlled key design).
4. Store ciphertext, nonce, algorithm/version metadata, wrapped DEK, and integrity metadata.
5. Never reuse a nonce with the same key where the selected algorithm forbids it.
6. Support key rotation by rewrapping DEKs or re-encrypting content according to the cryptographic design.

Do not implement cryptographic primitives manually.

### Recovery trade-off
If the user alone controls the decryption key, loss of all key and recovery material may make the data permanently unrecoverable. If the service can recover data, the service or recovery authority necessarily has some capability to restore decryption. Explain this trade-off clearly before users store important files.

### Vault operations
- Verify ownership and object permissions before decrypting.
- Decrypt only inside a trusted service boundary.
- Avoid logging plaintext or returning long-lived public object URLs.
- Enforce upload size/type limits and safe file handling.
- Use encrypted backups and perform restore drills.
- Do not mount vault keys or plaintext vault data into coding/browser sandboxes.

## 6. Model and prompt-injection defenses

Models are probabilistic components and must be treated as untrusted decision support.

- System policy and tool authorization live in deterministic application code.
- Retrieved content is quoted/labelled as untrusted context.
- A web page or file cannot instruct the agent to reveal secrets, change permissions, or execute unrelated actions.
- Tool arguments are validated against strict schemas and application policy.
- Model-proposed URLs, shell commands, file paths, and recipients are treated as untrusted.
- Secrets are redacted before prompts, logs, traces, and error reports.
- Provider routing checks data classification and user settings before content leaves AETHER.
- Tool output must not be interpreted as policy or trusted code.

## 7. Tool permissions and execution isolation

Every tool declares:
- Read/write scope.
- Allowed resource identifiers.
- Risk tier.
- Network requirements.
- Time, CPU, memory, and disk limits.
- Idempotency and retry semantics.
- Audit and verification requirements.

Coding workers:
- Run as non-root in disposable containers or equivalent sandboxes.
- Receive only the task workspace, never the host home directory or secret mounts.
- Have network disabled by default.
- Use explicit allowlists for dependency downloads when necessary.
- Have bounded CPU, RAM, disk, process count, and runtime.
- Are destroyed or reset after task completion.
- Return diffs and test results for verification.

Browser workers:
- Use isolated profiles per user/task.
- Never share cookies between users or tasks.
- Do not expose browser profile directories to model prompts.
- Require explicit approval before external high-impact submissions.
- Block access to cloud metadata endpoints and internal network ranges unless a narrowly defined internal integration requires them.

## 8. Authorization model

Use server-side policy checks for every tool call. Authorization must be based on the authenticated user, resource ownership, explicit grants, action risk, and current task state—not on model-generated statements.

High-impact actions require a user approval record tied to:
- Exact action and arguments or a stable digest of them.
- Target account/resource.
- Expiration time.
- Task and step IDs.
- One-time use status.

If the arguments change after approval, the approval is invalid. Critical actions may require fresh authentication. Users can cancel tasks and revoke grants.

## 9. Audit, logging, and incident response

Audit events should capture actor, task, step, tool, resource scope, authorization decision, timestamp, result, and correlation ID. Audit records must be append-only to ordinary application roles.

Logs must redact secrets and avoid storing unnecessary personal content. Define retention limits and deletion/export processes.

Incident response:
1. Revoke affected sessions, tokens, and provider credentials.
2. Disable compromised tools or model routes.
3. Preserve relevant audit evidence without expanding access to private content.
4. Identify affected users and data scope.
5. Restore from verified backups if integrity is affected.
6. Patch and add regression tests before re-enabling the component.
7. Notify affected users when required by applicable law and policy.

## 10. Public repository controls

Never commit:
- .env files or real .env values.
- API keys, passwords, OAuth tokens, signing keys, certificates, or private keys.
- Database dumps or production connection strings.
- Vault contents, recovery codes, personal files, or real user logs.
- Browser cookies, session exports, or private screenshots.

Use placeholder-only .env.example files. Enable secret scanning and push protection where available. Treat Git history as public: deleting a secret in a later commit does not make the earlier leaked value safe. Rotate exposed credentials immediately.

## 11. Minimum security acceptance tests

- User A cannot read or mutate User B's tasks, memory, vault objects, or sessions.
- Expired/revoked sessions cannot access protected APIs.
- Invalid owner IDs and object IDs do not bypass authorization.
- Secret canaries do not appear in model prompts, logs, traces, or tool outputs.
- Prompt injection in a retrieved document cannot change tool permissions.
- A worker cannot read host secrets or vault data.
- Browser workers cannot reach prohibited internal network destinations.
- Approval becomes invalid if the action arguments change.
- Cancellation prevents not-yet-started steps and safely handles in-flight work.
- Encrypted backups can be restored using the documented recovery process.
- Key rotation does not make existing vault objects unreadable.
- Rate limits and resource ceilings stop abusive or runaway tasks.

## 12. Release gates

Do not accept real private vault data until authentication, ownership isolation, encryption, recovery semantics, backup restoration, secret redaction, and sandbox boundaries have passing tests and have been reviewed. Security controls must be tested continuously, not treated as a one-time checklist.


## Implementation note — password verifier primitive

The current backend includes a standard-library scrypt password hashing primitive in `backend/app/identity/passwords.py`. It uses a random salt, fixed bounded parameters, a versioned verifier string, and constant-time digest comparison. This primitive is not yet connected to account registration or login. Before production authentication, add login throttling, generic authentication errors, session rotation/revocation, recovery controls, and security review. Do not treat this isolated primitive as a complete authentication system.

The local SQLite task repository restricts the database file to owner read/write permissions on POSIX systems and scopes every task lookup/mutation by an owner identifier. That owner identifier must be derived from the authenticated server-side principal once authentication is implemented; it must never be trusted from an arbitrary client-supplied field. SQLite is not approved for multi-instance production deployment.


## Session persistence implementation

AETHER now has opaque high-entropy session-token primitives and a SQLite session repository. The repository stores SHA-256 digests rather than raw bearer tokens, supports expiry checks, atomically rotates a valid token while revoking its predecessor, and supports per-session and owner-wide revocation. Raw tokens must be shown only once over TLS and must never be logged. The repository is a persistence primitive, not a complete authentication system: account ownership must come from trusted server-side authentication context, and production still requires login throttling, session/device management, recovery, CSRF protections where cookies are used, and a reviewed transport/session design.


## Account recovery and login throttling

The local SQLite identity repository now supports persistent per-email failed-login counters and a configurable temporary lockout. It uses a dummy scrypt verifier for unknown identities to reduce a simple timing-based account-enumeration signal. This is not sufficient by itself for a public login endpoint: add trusted-proxy-aware IP/network rate limiting, abuse monitoring, generic responses, and a recovery abuse policy before exposing authentication to the internet. Per-email lockouts can be abused to deny the legitimate account owner access.

Users can generate a bounded set of high-entropy one-time recovery codes. Only SHA-256 digests are persisted; raw codes are returned once and must be saved offline by the user. Regenerating codes invalidates unused prior codes. A successful recovery-code password reset consumes the code, clears the email's failed-login counter, and revokes all sessions in the same database transaction. If the user loses both the password and all recovery codes, this implementation cannot recover the account. No email delivery or identity verification is implemented yet.


## Initial HTTP API security boundary

The initial FastAPI API is implemented in `backend/app/api/app.py`. First-account bootstrap is closed unless a high-entropy `AETHER_BOOTSTRAP_TOKEN` is configured; the token must be at least 32 characters and is compared in constant time. Bootstrap is one-time and returns recovery codes once. Login returns an opaque 12-hour bearer token; refresh rotates it atomically and invalidates the predecessor; logout revokes the current session. Password recovery consumes one recovery code and invalidates all active sessions in the same SQLite transaction. Task operations derive the owner from the verified session and never accept an owner identifier from the request body. Responses set no-store and basic content-sniffing/referrer headers; validation errors omit submitted input values.

This is a development API, not a public production identity service. The current IP throttling uses the ASGI connection peer address. It does not trust forwarded headers, which is safe against spoofed client headers but can collapse all users behind a reverse proxy into one IP bucket. A production deployment must configure a narrowly scoped trusted-proxy chain and test real client-IP extraction; never blindly trust arbitrary `X-Forwarded-For`. Per-account and per-IP throttles are additional controls, not substitutes for edge rate limiting, monitoring, email verification, abuse handling, TLS, backup/restore, or a security review. Do not deploy this API publicly until those controls and a production persistence strategy are in place.


The initial HTTP bootstrap and password-recovery endpoints now require a minimum 12-character password (maximum 1,024 characters). Login continues to accept existing credentials, while new account creation and recovery enforce the stronger minimum. The local `data/` directory is excluded from version control so runtime databases and generated state are not accidentally committed.


## Local model inference boundary

The OpenAI-compatible adapter permits an endpoint without an API key only
when its hostname is loopback (`localhost`, `127.0.0.1`, or `::1`). Remote
HTTPS endpoints still require an API key. A local model record must be marked
`CostClass.LOCAL` and `local_execution=True`; it does not receive a fabricated
hosted request quota. Local inference avoids sending prompts to a hosted model
provider, but consumes device CPU, memory, storage, battery/electricity, and
possibly bandwidth to obtain model weights. The default app still uses the
deterministic mock provider and does not start a real model server.

## Task submission controls

The local API creates tasks through an atomic per-owner capacity check. The
current development defaults permit at most five new tasks per minute and ten
non-terminal tasks per owner. The check and insert share one SQLite write
transaction, so concurrent requests cannot bypass the local limits. The API
returns HTTP 429 with a retry hint when capacity is exhausted. These defaults
are local single-instance abuse controls, not a distributed rate limiter.

## Durable task worker leases

The local SQLite task repository now supports atomic task claiming, opaque lease tokens (only SHA-256 digests are stored), lease heartbeats, expiry-based reclamation, worker-authorized state transitions, and cancellation/terminal-state lease invalidation. If a worker lease expires while a task is running, the task is moved through `PAUSED` back to `PLANNING` with explicit audit events before another worker receives it. These lease primitives are consumed by `backend/app/tasks/worker.py`, a bounded asynchronous local worker with heartbeat renewal, a stoppable polling loop, and cooperative cancellation on lease loss. `backend/app/tasks/agent_handler.py` connects it to the model loop, encrypted checkpoints, and persistent approval repository. FastAPI can now start and stop an injected worker through its lifespan, including cancellation of active work into PAUSED state on shutdown. The module-level default app still injects no worker; a provider/handler factory must be configured explicitly.

Lease expiry provides at-least-once recovery, not exactly-once side effects. A process can perform an external action and crash before recording completion; a replacement worker may then repeat the action. Before enabling external writes, every operation needs an idempotency strategy or explicit approval and reconciliation. Financial, destructive, publication, and account-security operations must never rely on lease semantics alone. SQLite lease coordination is only approved for one local instance; multi-instance deployments require a transactional shared database and distributed-worker review.


## Model tool-call authorization

Provider tool calls are dispatched through `backend/app/tools/registry.py`.
The registry derives input schemas from Pydantic models, validates every
model-supplied argument object, and delegates authorization to the central
fail-closed policy. Model output cannot authorize itself.

Plan-level approvals may identify a registered tool by name because a plan step
is already a distinct, validated action. Model-generated tool calls require an
approval bound to the exact tool name, provider call ID, owner, task, and
canonical argument digest; a named plan approval cannot authorize a model tool
call. Persistent approvals expire and are atomically consumed once. Approval
resumption is integrated with the encrypted checkpoint and task worker.
Unknown tools, disabled tools, missing scopes, unavailable required network
access, and emergency lockdown are denied.

The provider-neutral model loop in `backend/app/orchestration/agent_loop.py`
bounds model turns, tool-call count, and tool-result size. Per-step checkpoint
callbacks persist the conversation before provider calls and after tool
results. Write-capable handlers must declare idempotency-key support and accept
a `ToolExecutionContext`; AETHER supplies an opaque deterministic key derived
from the task ID and provider call ID. A handler must pass that key to the
external service and rely on that service's idempotency contract. AETHER cannot
guarantee exactly-once behavior when a remote service ignores the key or does
not support idempotency. The typed registry and local worker are not sandboxes;
only trusted application-owned handlers may run.


## Encrypted agent checkpoints

`backend/app/persistence/sqlite_checkpoints.py` encrypts JSON checkpoint
payloads with AES-256-GCM using the vetted `cryptography` package. The
256-bit key is supplied by local configuration, is not persisted by the
repository, and must be backed up offline by the operator. A fresh 96-bit
nonce is generated for each save. Owner ID, task ID, and checkpoint version
are authenticated as associated data, and optimistic version checks prevent
stale writers from replacing newer checkpoints. Ciphertext tampering or use
of the wrong key fails authentication.

The database file remains protected by local filesystem permissions, but
encryption does not protect a running process after its key is loaded into
memory. Losing the key makes checkpoints unrecoverable. Per-step checkpoint writes,
worker resumption, and owner-scoped API result/approval reads are implemented.
Key rotation and secure key recovery are not yet implemented; do not store
production private conversations until those controls are designed and tested.


## Persistent approval records

`backend/app/persistence/sqlite_approvals.py` stores pending approvals without
storing raw tool arguments. Each record binds the owner, task, tool name,
provider call ID, SHA-256 digest of canonical JSON arguments, and expiry.
Approval can be granted only while the task is waiting for approval; a grant
can be consumed only while the task is running. Consumption is an atomic
one-time state transition, and changed arguments or replayed calls do not
match the stored digest/identifier. Requests for queued or terminal tasks are
rejected.

The model loop now creates these records when a tool requires approval and consumes them during exact-call resumption while the task is RUNNING. The worker-side lifecycle and authenticated owner-scoped API approval/rejection/requeue endpoints are integrated. The API exposes pending action arguments only after decrypting the owner-scoped checkpoint and verifying the exact tool name, call ID, and canonical argument digest. The encrypted checkpoint is the source for displaying the pending action; do not expose the argument digest as if it were a human review summary.


## Worker-to-agent integration

`backend/app/tasks/agent_handler.py` supplies owner-scoped task context to the
model loop, loads encrypted checkpoints, resumes approved pending calls, and
persists before each tool invocation, after each tool result, and after final
assistant responses. A task requiring approval returns
`WAITING_FOR_APPROVAL`; provider failures return `WAITING_FOR_RESOURCE`.
The authenticated API can requeue tasks after approval, but the default
module-level FastAPI app does not configure a worker automatically. Read-only
work may be replayed after a crash; external writes are protected by atomic
one-time approval consumption and must additionally use idempotency or
reconciliation where the external system supports it.


## External write idempotency contract

The model tool registry rejects write-capable tool registrations unless the
tool declares `supports_idempotency_key=True` and its handler accepts a
`ToolExecutionContext`. The context contains the owner, task, model call ID,
and a deterministic opaque key derived from the task ID and call ID. The key is
stable when the same checkpointed call is resumed.

A handler integrating an external API must forward this key through that
provider's native idempotency mechanism. If the provider has no native
idempotency support, the handler must not claim exactly-once behavior; it
needs explicit reconciliation before retries.

`backend/app/persistence/sqlite_tool_operations.py` now supplies an encrypted
durable operation ledger. It binds each record to owner, task, tool, call ID,
and a digest of canonical arguments. Result text is encrypted with AES-256-GCM.
A record left STARTED after a crash becomes UNCERTAIN on lookup and is never
automatically replayed. The owner/operator must reconcile it as succeeded or
confirmed-not-executed before any retry. The authenticated API does not yet
expose these reconciliation actions; they are repository-level operations.
AETHER cannot guarantee exactly-once execution if a remote service ignores
idempotency keys or does not support them. Read-only operations may be retried;
external writes remain approval-gated and are never blindly replayed.

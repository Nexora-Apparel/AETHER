# AETHER — Current Capabilities and Limits

**Repository:** [Nexora-Apparel/AETHER](https://github.com/Nexora-Apparel/AETHER)  
**Operating constraint:** ₦0 software spend; local-first  
**Last reviewed:** 2026-12-28

This document separates implemented behavior from planned architecture. AETHER
is an early local development system, not a hosted commercial assistant.

## What works in the repository

### Identity and local API
- First-account bootstrap, login, logout, token refresh, password recovery, and
  one-time recovery codes.
- Owner-scoped task, memory, approval, operation, and result endpoints.
- SQLite local persistence with private file permissions and optimistic
  version checks.
- Bounded task creation and queue limits.

### Tasks and agent execution
- Separate short task title and encrypted instruction body (up to 16 KiB).
- Task instructions are encrypted before the task is queued.
- Durable task lifecycle, worker leases, heartbeats, cancellation, pause/resume,
  and recovery after expired leases.
- Bounded provider-neutral model/tool loop with structured tool-call history.
- Encrypted checkpoints allow a task to resume after approval or interruption.
- Exact-call approvals bind the tool name, call ID, and canonical arguments.
- External write operations use a task-scoped idempotency ledger. Uncertain
  actions are never blindly replayed; the owner must reconcile the outcome.

### Memory
- Encrypted semantic, episodic, and procedural memory.
- Memory sharing is disabled by default and must be explicitly enabled per
  record.
- Task classification filters which memory records may reach a model.
- Retention expiry, owner-scoped CRUD, and optimistic edit/delete checks.

### Models and zero-budget behavior
- Deterministic mock provider works offline and costs nothing. It returns a
  fixed response and is for lifecycle testing, not real reasoning.
- Optional OpenRouter free-model route checks the provider-reported free quota
  before each request and has no paid fallback.
- The remote OpenRouter route accepts public-classified tasks only.
- Confidential is the default task classification.
- No API key or quota is assumed to be free indefinitely.

### Built-in tools
The current default registry contains three offline read-only utilities:
- Basic arithmetic through a strict AST allowlist.
- UTC time.
- Text statistics.

The tool registry validates arguments and applies central authorization.
External write tools require an idempotency contract and approval.

### Phone-first interface
- Responsive same-origin web control panel served at `/`.
- Account setup, task creation, status/history, approvals, operation
  reconciliation, and memory management.
- Installable PWA shell caches static UI assets only. It never caches API
  responses, credentials, tasks, or personal memory.
- One-time recovery codes are displayed during first-account setup.

### Cloudflare background task path (implemented in PR; not deployed)
- Python Worker scheduled handler preserves the FastAPI ASGI fetch path.
- Wrangler config includes a 15-minute UTC Cron Trigger.
- Each invocation claims at most one D1 task with a renewable lease.
- Task instructions are decrypted only after claim; generated text results are AES-GCM encrypted and owner-scoped.
- The runner is limited to text artifacts, at most one calculator tool call, a 1,024-token final output, and five scheduled task attempts per UTC day. It cannot perform external side effects.
- Resource failures defer to waiting_for_resource; owners can resume or cancel with optimistic version checks.
- The code is not live until the reviewed deployment applies migration 0008 and the Cron Trigger. Local scheduled-event and production cron tests remain outstanding.

## What AETHER cannot currently do

- It is not a continuously hosted cloud service and does not run while the
  phone/backend is off.
- It does not provide unlimited free model inference, cloud storage, or
  background execution.
- The mock provider does not generate intelligent answers.
- The optional hosted free model needs the user's own API key and available
  provider quota; it is limited to public data.
- There is no general web search, browser automation, email connector, social
  media connector, arbitrary file upload, or external account integration yet.
- There is no isolated OS/container sandbox for generated code or shell.
- There is no native Android APK, encrypted file vault, or
  multi-device/cloud database. The current client is an installable PWA shell; it still requires the same-origin backend to be running.
- SQLite is single-instance local development storage, not a production
  multi-instance database.
- Task titles remain plaintext metadata. Keep private details in the encrypted
  instruction field, not the title.

## Verified engineering state

GitHub Actions run
[51614395166](https://github.com/Nexora-Apparel/AETHER/actions/runs/51614395166)
passed on Python 3.11 with **258 tests**, backend compilation, Python package
asset checks, shell launcher checks, and JavaScript syntax checks.

A green test suite verifies repository code and deterministic tests. It does
not prove that the project has been installed or run on the owner's Android
device, nor that a hosted model account has usable free quota.

## Remaining setup that requires the device owner

1. Install Python 3.11+, Git, and required packages in Android Termux (or use a
   suitable computer).
2. Clone the public repository and install the project dependencies.
3. Generate and back up the bootstrap and checkpoint keys locally.
4. Configure the ignored local `.env` file. Never commit keys.
5. Start the local mock-worker launcher and open `http://127.0.0.1:8000` on
   the same device.
6. Save the one-time account recovery codes offline.

These steps are not performed by GitHub CI. The local backend binds to loopback
and must not be exposed directly to the public internet.

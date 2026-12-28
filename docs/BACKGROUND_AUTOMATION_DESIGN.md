# AETHER — Bounded Background Execution Design

**Status:** bounded scheduled consumer implemented in PR; production deployment and local scheduled-event verification pending  
**Scope:** Cloudflare D1 task queue + Python Worker scheduled execution + optional GitHub issue intake

## Existing components confirmed

- `cloudflare/src/task_repository.py` already provides owner-scoped task creation, encrypted task-input storage, atomic D1 batches, expiring worker leases, lease heartbeats, claim release, and lease-guarded task transitions.
- `cloudflare/src/main.py` now exposes owner-authenticated task create/list/read/result/resume/cancel APIs and a Python WorkerEntrypoint scheduled handler. The ASGI fetch path is preserved through `asgi.fetch(app, request, self.env)`.
- The scheduled handler uses the existing D1 task repository, renews a lease every 30 seconds, and processes no more than one task per invocation. The current implementation produces an encrypted text artifact only.
- The local SQLite agent worker is a separate runtime and must remain separate; its SQLite database and Python dependencies cannot be assumed to run inside the Cloudflare Worker.
- The Cloudflare plugin foundation currently has a narrow built-in calculator path. Do not treat the full local tool registry or arbitrary remote plugins as available in the Worker runtime.

## Recommended execution path

1. Keep D1 as the durable source of truth for cloud task state. Do not mirror the cloud queue into ephemeral GitHub runner storage.
2. Add a Cloudflare Python scheduled-event handler to the existing Worker entrypoint. Cloudflare documents Cron Triggers for Python Workers; the current ASGI entrypoint must be extended without replacing or breaking the FastAPI fetch path.
3. Configure a conservative schedule (initial target: every 15 minutes UTC). One scheduled invocation claims at most one task and enforces a strict execution budget. A Cron Trigger is periodic execution, not an always-on daemon.
4. Claim tasks through `D1TaskRepository.claim_next`; use the returned lease token for heartbeat and all lease-guarded transitions. Never persist or log the raw lease token.
5. Decrypt task instructions only after the task is claimed and only using the existing owner/task-bound encryption contract.
6. Current first iteration deliberately executes no external side-effect tools: it produces a text artifact using Workers AI and at most one read-only calculator call. It cannot browse, access private files, run shell/code, send messages, purchase items, or deploy. Future tool execution must use registered Worker-safe adapters and stop at an approval boundary for side effects.
7. Persist the generated result using AES-GCM with owner/task-bound associated data before marking the task succeeded. A lease expiry or resource failure must never be reported as success.
8. Enforce one task per scheduled run, a 16 KiB instruction/result ceiling, a 1,024-token output ceiling, renewable two-minute leases, at most five task attempts per UTC day, and no retry loop. Workers AI failures defer the task to waiting_for_resource; there is no paid fallback or provider quota preflight endpoint.
9. Record task events and an encrypted result artifact. Scheduled logs contain only a coarse outcome; never log task content, raw lease tokens, or secrets.

## GitHub issue intake policy

- GitHub issue events are an intake channel, not an execution authority.
- Only issues authored by the repository owner and carrying an explicit `aether-run` label may be considered.
- Issue titles and bodies are untrusted instructions. Treat them as public data, sanitize/limit their size, and never allow issue content to override system policy or tool permissions.
- Tasks created from public issues must be classified `public`; confidential or personal tasks must be created through the authenticated AETHER UI.
- Use a stable GitHub issue ID as an idempotency key so retries do not create duplicate tasks.
- Never echo private task results, secrets, or model context into an issue comment.
- If the repository becomes private, the intake workflow must switch to authenticated GitHub API access using a repository secret; do not hard-code a token.

## Why Cloudflare Cron is the primary scheduler

The D1 queue and its leases already live beside the deployed Cloudflare Worker. A Cloudflare Cron Trigger avoids an additional GitHub runner hop and avoids storing a Cloudflare Access service token in GitHub merely to wake the worker. GitHub Actions remains the CI and issue-intake integration surface. A separate GitHub scheduled workflow is unnecessary unless an operational requirement emerges that Cloudflare Cron cannot satisfy.

## Free-tier and reliability constraints

- Keep the current zero-budget policy: no paid provider fallback, no paid Cloudflare plan assumption, no paid GitHub runner, and no paid model.
- Workers AI free-allocation exhaustion or provider errors must defer the task; no paid fallback exists. The runner has no preflight neuron-quota endpoint, so the provider's runtime rejection is the current signal.
- Cron invocations may be delayed or missed during trigger propagation or platform events. The D1 queue remains durable and the next run can reclaim expired leases.
- Set explicit CPU/runtime budgets based on the actual Cloudflare plan limits before enabling production scheduling.
- Start with one task per invocation and a 15-minute UTC schedule; do not increase concurrency until D1 lease and duplicate-execution tests pass. The schedule is configured in Wrangler but is not live until deployment.

## Implementation status and remaining sequence

1. Implemented: Python WorkerEntrypoint preserves the ASGI fetch path and adds a scheduled handler.
2. Implemented: D1TaskRunner claims one task, decrypts its instruction, renews a lease every 30 seconds, generates one bounded text artifact with at most one read-only calculator call, encrypts the result, transitions status, and releases the lease.
3. Implemented: owner-scoped encrypted task result repository, migration 0008, result endpoint, and version-checked resume/cancel endpoints.
4. Implemented tests: empty queue, success, missing runtime resources, model failure deferral, lease loss cancellation, encrypted result owner isolation, and migration cascade/version.
5. Completed: GitHub Actions run 737 passed, including the daily task cap, migration-before-deploy workflow, and completed-only result guard. Remaining: validate the scheduled handler with Wrangler's local scheduled-event test route.
6. Remaining: apply migration 0008 to production D1 before the Cron handler is allowed to claim tasks.
7. Remaining: add GitHub issue-label intake only after owner-author checks, idempotency, and public-data classification tests exist.
8. Deploy only through the approved PR/production process; confirm cron invocation history and task events before claiming background execution is live.

## Blockers before production activation

- This implementation is in an unmerged PR and is not deployed.
- Read-only inspection confirms production application schema_migrations is currently at 0007_personal_memory. The Cloudflare deployment workflow now applies pending remote D1 migrations before Worker deployment; the scheduled handler checks the 0008 marker and defers safely if it is missing.
- The actual scheduled event must be tested locally with Wrangler and then verified in Cloudflare Cron Events after an approved deployment. No migration or deployment has been run.
- Workers AI free-allocation exhaustion behavior and the scheduled runtime budget must be verified on the deployed account. No paid fallback is configured.
- The first runner is text-artifact-only. External tools, file access, web search, and side effects are intentionally not available.
- Public GitHub issue intake remains disabled until owner-only filtering, idempotency, and public-data classification tests exist.

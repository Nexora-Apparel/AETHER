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
6. Current first iteration deliberately executes no external tools: it produces a text artifact using Workers AI only. It cannot browse, access private files, run shell/code, send messages, purchase items, or deploy. Future tool execution must use registered Worker-safe adapters and stop at an approval boundary for side effects.
7. Persist the generated result using AES-GCM with owner/task-bound associated data before marking the task succeeded. A lease expiry or resource failure must never be reported as success.
8. Enforce one task per scheduled run, a 16 KiB instruction/result ceiling, a 1,024-token output ceiling, renewable two-minute leases, and no retry loop. Workers AI failures defer the task to waiting_for_resource; there is no paid fallback.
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
- Cloudflare Workers AI quota must be checked/handled as a hard limit; when the free allocation is exhausted, stop or defer the task.
- Cron invocations may be delayed or missed during trigger propagation or platform events. The D1 queue remains durable and the next run can reclaim expired leases.
- Set explicit CPU/runtime budgets based on the actual Cloudflare plan limits before enabling production scheduling.
- Start with one task per invocation and a 15-minute UTC schedule; do not increase concurrency until D1 lease and duplicate-execution tests pass. The schedule is configured in Wrangler but is not live until deployment.

## Required implementation sequence

1. Add a Python scheduled handler alongside the ASGI app using the currently supported Workers SDK entrypoint pattern.
2. Extract a single-task executor that claims one task, decrypts input, runs the approved bounded tool/model loop, checkpoints, transitions status, and releases/renews its lease safely.
3. Add tests for empty queue, successful task, lease loss, expired lease recovery, duplicate schedule invocation, provider quota exhaustion, approval-required side effects, and malformed/untrusted issue input.
4. Add a GitHub issue-label intake workflow with least-privilege permissions and owner-author checks.
5. Configure the Cloudflare Cron Trigger in Wrangler and validate with the documented local scheduled-event test route before deployment.
6. Deploy only through the approved PR/production process; confirm cron invocation history and task events before claiming background execution is live.

## Blockers before production activation

- The scheduled handler and task executor are not implemented yet.
- The current Cloudflare runtime does not expose a queue-processing route or scheduled task consumer.
- Workers AI free-allocation exhaustion behavior and the actual scheduled runtime budget must be verified on the deployed Cloudflare Worker. The current runner does not have a provider-side preflight neuron quota endpoint.
- Public GitHub issue intake must remain disabled until owner-only filtering, idempotency, and public-data classification tests exist.

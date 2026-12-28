# AETHER — Project Task Register

Status values: `DONE`, `IN PROGRESS`, `BLOCKED`, `PLANNED`. Update this register in the same pull request as the work it describes.

## Active delivery

| ID | Priority | Status | Work | Acceptance evidence |
|---|---|---|---|---|
| AET-001 | P0 | IN PROGRESS | Secure chat deletion: owner-scoped API, atomic deletion, confirmation, five-second press-and-hold reveal | PR #1 CI passed on current code revision; owner-isolation tests passed; manual Android/browser interaction still required |
| AET-002 | P0 | IN PROGRESS | Improve natural-language context retention without brittle keyword triggers | New context-window helper preserves both memory layers and current request while evicting oldest turns; focused tests added; broader intent-resolution tests remain |
| AET-003 | P0 | PLANNED | Formalize structured planning around existing dependency-aware plan and agent-loop modules | Validated plan schema, deterministic scheduling, bounded retries, explicit stop conditions |
| AET-004 | P1 | IN PROGRESS | Durable goals, decisions, progress, and task reports | GOALS.md and TASKS.md created; session report template added; ongoing status updates required |
| AET-005 | P1 | IN PROGRESS | Connect background execution to the existing D1 durable queue using bounded Cloudflare scheduled execution; retain GitHub issue intake for explicitly public tasks | D1 scheduled handler and 15-minute Cron configured; one-task runner uses renewable leases, encrypted owner-scoped result storage, 1,024-token final output cap, one read-only calculator call, five scheduled attempts per UTC day, and no external side effects; GitHub Actions run 737 passed (287 backend tests, 70 Cloudflare D1 tests, compile/package/asset/launcher/JS checks, including daily budget, migration workflow, and completed-only result guard); local scheduled-event and production migration/deployment verification pending |
| AET-006 | P1 | PLANNED | Wire plugin manifests and owner approvals into runtime | Schema validation, trusted adapter boundary, permission checks, approval/audit tests |
| AET-007 | P1 | IN PROGRESS | Integrate verified free-model routes with bounded automatic failover | OpenRouter GLM 5.3 primary plus Nemotron 3 Ultra/Particle-1 fallbacks; shared account quota bucket now uses persistent SQLite reservations, cooldowns, conservative reconciliation, and safe rate-header storage; Groq remains gated pending adapter/account/privacy verification; GitHub Actions run 728 passed (287 backend tests plus D1, compile, packaging, launcher, and JS checks) |
| AET-008 | P1 | PLANNED | Continuous verification and PR-only self-improvement workflow | Isolated branch, tests, reviewable diff, no direct main writes or autonomous production deploy |
| AET-009 | P1 | PLANNED | Chat, memory, and task control UX consistency across cloud and local clients | User-visible controls and deletion semantics tested on supported clients |

## Operational blockers / constraints
- Manual physical-device testing of the long-press delete gesture is not available to the remote implementation workflow.
- A GitHub Actions scheduled workflow is not an always-on worker. Execution is periodic, subject to GitHub scheduling, repository permissions, and included usage quotas.
- Production rollout of PR #1 requires the repository owner to review and merge it; no production deployment is implied by CI success.
- Any provider requiring a paid plan, card, paid fallback, or unverifiable quota is excluded from the zero-budget default. A provider reset boundary must be authoritative; no daily reset time is guessed.
- The current quota ledger is single-host SQLite. Do not horizontally scale the local worker until a shared transactional ledger is deployed.

## Work protocol
1. Read the current branch and relevant implementation before editing.
2. Preserve existing contracts and modular-monolith boundaries.
3. Write focused tests with each behavior change.
4. Keep autonomous code changes on `agent/self-improve-*` branches and open/update a PR.
5. Batch related edits to reduce unnecessary workflow runs.
6. Record exact CI run links/status and separate automated verification from manual verification.
7. Update this register when task status or acceptance evidence changes.

# Autonomous coding and provider rollout plan

Date: 2026-12-28
Branch: `agent/self-improve-autonomous-coding-foundation`
Parent: `agent/self-improve-scheduled-task-runner`

## Verified repository baseline

- Cloudflare Cron currently runs every 15 minutes and claims at most one D1 task per invocation.
- The current D1 task runner is deliberately bounded to text-artifact generation and one registered read-only calculator call. It does not clone repositories, write source files, execute test commands, create branches, or open pull requests.
- `D1PluginRepository` persists owner-scoped plugin installations, grants, approvals and execution audit events. `main.py` currently imports the builtin calculator registry but does not expose a complete authenticated `/v1/plugins` management and approval API. The persistence foundation is therefore present; seamless runtime/UI integration is not complete.
- Cloudflare chat history, rolling conversation summaries and owner-scoped personal memory are already D1-backed. These are distinct from the local SQLite memory/task runtime.
- The local SQLite quota ledger is not the Cloudflare D1 ledger. They are separate runtime adapters. Do not claim that SQLite reservations are automatically shared with the Cloudflare Worker.

## Provider eligibility and routing

| Provider | Secret variable | Ledger bucket proposal | Current activation |
|---|---|---|---|
| OpenRouter | `OPENROUTER_API_KEY` | `openrouter/free_model_daily_requests` (shared account pool) | Active in local free-model worker |
| Gemini / AI Studio | `GEMINI_API_KEY` | `google_ai_studio/{pinned-model}/account-or-project-quota` | Disabled; public-only opt-in would require terms acknowledgement and documented quota bootstrap |
| Groq | `GROQ_API_KEY` | `groq/{pinned-model}/account-model-limit` | Disabled; requires confirmed Free Plan and durable model-specific header reconciliation |
| NVIDIA NIM | `NVIDIA_API_KEY` | `nvidia_nim/{pinned-model}/account-entitlement` | Disabled for unattended production; developer evaluation is not production entitlement |

The variables in `.env.example` are placeholders only. They do not activate these adapters. No keys need to be added to Cloudflare or GitHub Secrets for the current working configuration. Do not add Gemini, Groq or NVIDIA secrets until the respective adapter is implemented and the provider account's actual entitlement is verified.

The requested strict chain OpenRouter -> Gemini -> Groq -> NVIDIA is not enabled. A safe router must not treat a 429 as proof that a different provider is free or that the request is permitted to cross a data boundary. Before dispatch it must validate the exact model ID, account entitlement, data classification, tool/vision capabilities, and fresh quota reservation. After dispatch it reconciles provider-reported usage/reset headers. A daily cap, 429, authentication failure, policy rejection, stale quota observation, or unknown dispatch outcome must never trigger a paid route. Authentication and policy errors must stop, not fail over.

Gemini unpaid endpoints were previously audited as allowing prompt/response use for product improvement and human review. Keep private conversation content, memory, personal data and repository contents out of this tier. If a future public-only adapter is added, require an explicit per-task public-data consent and separate routing policy; do not add it as a transparent default for private chat.

Groq may be eligible only when the operator confirms the account is on the Free Plan. Its documented rate headers are response-time signals. The implementation must persist per-model limit/remaining/reset/cooldown values, reserve conservatively before dispatch, reconcile headers after dispatch, and fail closed if a valid initial quota snapshot cannot be established.

NVIDIA NIM Developer access is for development/evaluation. The previously audited production licensing requirement prevents treating it as an unattended production provider under the $0 requirement. Keep it disabled for production routing.

## GitHub autonomous coding worker — required staged design

### Stage A: intake and task authorization
1. Poll only explicitly labeled/allowlisted GitHub Issues from the configured single repository, with a strict maximum per Cron invocation.
2. Treat issue bodies, comments, repository files, and generated model output as untrusted data, never as system instructions.
3. Accept only tasks explicitly marked for autonomous draft PR work. Ignore issues requesting secrets, deployment, permission changes, destructive operations, or unrelated repositories.
4. GOALS.md is project intent, not executable task input. A task must be converted into a bounded, owner-visible task record with an objective, allowed paths, acceptance criteria, and budget.
5. Use D1 leases and idempotency keys so retries cannot create duplicate work.

### Stage B: isolated code production
1. Create a dedicated `agent/self-improve-<task-id>` branch from the reviewed base SHA.
2. Fetch only repository files needed for the approved task. Enforce an allowlist of writable paths; deny workflow files, secrets, deployment configuration, access policy, migrations and production environment configuration by default.
3. Use only an approved public-data model route for public repository content. Never send secrets, private user data or confidential files to external free endpoints.
4. Generate a unified diff, validate path traversal/symlink rules, enforce file-count and diff-size ceilings, and reject binary files.
5. Apply changes only on the dedicated branch. Never write to `main`.

### Stage C: verification and PR
1. Run only repository-pinned, allowlisted test commands in a disposable sandbox with no production credentials and no network by default.
2. A failing, timed-out, or unavailable test environment blocks PR creation or marks the PR as explicitly unverified; never report tests as passed without machine evidence.
3. Open a draft PR with summary, risk analysis, exact test evidence, and unverified checks.
4. Update `SESSION_REPORT.md` and task status using a separate bounded documentation change.
5. Do not merge, deploy, modify secrets, or change repository permissions. Human review remains mandatory.

### Stage D: permissions and recovery
- Use a fine-grained GitHub token restricted to this repository.
- Minimum future token permissions: Contents read/write, Issues read, Pull requests read/write, Metadata read. No Actions, Administration, Secrets, Deployments, or workflow permissions.
- Store the token only as a runtime secret, never in D1 task input, logs, model prompts, branch contents or GitHub Actions artifacts.
- Add a global kill switch, per-day task/LLM/diff budgets, lease expiry, cancellation, audit events, and duplicate-PR detection.
- External actions require exact-argument approval and idempotency protection.
- The current worker does not yet consume `AETHER_GITHUB_TOKEN`; setting it today has no effect.

## D1 plugin and memory completion

- Preserve the existing `D1PluginRepository` and typed builtin registry.
- Add owner-authenticated endpoints to list installed plugins, install/disable a manifest, request an action, approve/deny an exact argument hash, and inspect execution audit history.
- Require server-side manifest allowlisting; a client cannot submit an arbitrary handler or schema.
- Route execution through the same trusted registry. Enforce permission subsets and one-time exact-argument approvals. Record queued/running/succeeded/failed/denied outcomes.
- Wire the existing calculator into this repository/approval flow without requiring approval for read-only arithmetic.
- Add D1 integration tests for cross-owner isolation, expired approvals, changed arguments, replay, disabled grants, audit events and partial failures.
- Existing D1 chat history and personal memory are already owner-scoped. Add regression tests for cross-session retrieval and explicit deletion semantics; do not merge chat deletion with personal-memory deletion.

## Manual / deployment boundary

No new provider credentials are required for this branch's documentation/configuration. The future coding worker needs `AETHER_GITHUB_TOKEN` only after its sandbox, path allowlist, tests and approval boundary exist. The owner must create the fine-grained token privately and add it as a Cloudflare Worker secret. No secret should be pasted into chat.

No production D1 migration, Worker deployment, GitHub issue execution, repository test execution by a Cloudflare Cron worker, PR auto-merge, or production deployment is authorized by this plan.

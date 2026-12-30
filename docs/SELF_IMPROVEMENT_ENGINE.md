# AETHER Self-Improvement Engine

## Runtime components

- Performance evaluator: records scheduled-task outcomes in D1 and calculates a 30-day success/deferred/failure score.
- Experience learning: stores deduplicated, confidence-scored operational lessons in D1. Credential-like text is rejected.
- Self-coding workspace: inspects the repository through GitHub REST, asks Workers AI for one bounded source-file proposal, validates the path and content size, then creates an isolated agent/self-improve-* branch and pull request. When an authenticated chat request asks to inspect AETHER's code, the server deterministically reads a bounded set of current default-branch source files and supplies them to Claude or the direct chat fallback as untrusted code evidence. This inspection is read-only.
- Knowledge research cycle: combines repository inventory with persisted performance evidence before asking the model to propose a change.
- Improvement evaluator: exposes baseline/candidate/regression scoring; the first scheduled implementation uses the measured 30-day performance score as evidence and delegates actual regression validation to required PR CI.
- Idle scheduler: runs from the existing 15-minute Cron. D1 migration, due-time, enabled-state and daily-cap checks run before GitHub or Workers AI is touched. It is capped at one improvement cycle per UTC day.
- Versioned history: D1 run/audit rows persist status, score, branch and PR number. SESSION_REPORT.md records repository-level implementation and verification history.

## GitHub credential

Set the Cloudflare Worker secret named `AETHER-Cloudflare-GitHub` for scheduled credential verification and unattended PR creation. Use a fine-grained GitHub personal access token restricted to Nexora-Apparel/AETHER with:
- Contents: Read and write
- Pull requests: Read and write
- Metadata: Read-only (mandatory)

No Actions write permission, administration permission, workflow permission, or repository permission-management scope is needed. Store it as the `AETHER-Cloudflare-GitHub` Worker secret in Cloudflare. Never place it in `[vars]`, source control, logs, or chat.

Without this secret, the scheduled improvement cycle stops after its SQL preflight and consumes zero AI Neurons. Ordinary chat and task execution do not require this secret; code-inspection requests explicitly report that source was not inspected when the secret is missing or GitHub read access fails.

## Safety boundary

The GitHub workspace has no merge, deployment, branch-protection, collaborator, or permission-changing method. Its write path is restricted to source/document allowlisted paths and the agent/self-improve-* branch prefix. It creates a PR targeting the repository default branch; CI runs from the repository's existing pull-request workflow. AETHER never merges that PR. Production deployment remains the existing main-branch workflow, so a human-approved merge is required before deployment.

## Budget and limits

No new paid service, model provider, Worker, D1 database, or storage product is introduced. The scheduled improvement cycle is capped at one per UTC day and uses the existing Workers AI binding. Workers AI free allocation is shared with the rest of AETHER; the cap reduces risk but cannot guarantee the account never exceeds its free allocation if other workloads consume it. No paid fallback is configured.

## Validation boundary

Repository CI validates the generated PR using the existing unit-test workflow. The Worker does not run arbitrary shell commands or execute generated code itself. A PR is a proposal, not proof of correctness; CI must pass and the owner must review it before merge.


## Diagnostic and proposal evidence guardrails

- The research cycle retrieves recent confidence-ranked lessons from D1 and supplies them to the evaluator. Lessons are historical evidence, not facts: the evaluator must verify them against the pinned source revision.
- A behavioral proposal must contain both a bounded unified-diff source patch and a focused regression-test patch. Hunks are applied only when their context matches the pinned source; both resulting files are committed to the same isolated branch and reviewed in one pull request.
- The research source is fetched at a specific default-branch commit. Before creating the proposal branch, the workspace confirms that the default branch still points to that commit; stale proposals are rejected.
- Open self-improvement PRs are checked for the same target and regression-test pair to avoid duplicate proposals.
- Candidate CI is compared with a successful run from the exact base commit of the PR when GitHub provides that SHA. A different main-branch commit is not an acceptable baseline.
- Test-file writes are limited to conventional Python test modules. Workflow files, deployment configuration, secrets, credentials, and release controls remain excluded.
- CI eligibility means eligible for human review only. It never authorizes automatic merge or deployment.

- Diagnostic findings are persisted in the D1 evidence ledger with a source commit, file and line range, observed/expected behavior, supporting evidence, confidence, and a stable fingerprint. Duplicate findings are suppressed.
- Model-generated findings are always stored as `unverified`; model confidence cannot promote a claim to verified. Verification requires independent evidence and review.
- Migration `0014_diagnostic_evidence` is required by the scheduler preflight, so the engine will not run against a partially migrated schema.
- The public health check now requires migration `0014_diagnostic_evidence` and reports that latest applied schema version, rather than reporting the older self-improvement migration.


## Immediate owner-triggered execution

The owner may start a self-improvement cycle through the authenticated POST /v1/self-improvement/run endpoint. It invokes the same credential verification, CI feedback, evaluation, evidence-backed research, and isolated proposal workflow used by cron. The manual trigger bypasses only the scheduled next_run_at timestamp; it does not bypass the existing one-cycle-per-UTC-day budget or the active-cycle guard. A run can therefore start immediately only when the daily slot is still available. The endpoint executes the bounded cycle in the request and returns its final result; it does not create an unbounded background queue. All generated changes remain isolated pull requests and require owner review and a separate release action.

The immediate endpoint is intentionally synchronous so the caller receives a completed or failed outcome rather than a misleading queued acknowledgement.


## Mobile app, media and creator sessions

The Cloudflare Worker serves a standalone PWA with a versioned offline app-shell cache. Authenticated conversation content is cached in the owner's browser IndexedDB for offline reading; API responses and credentials are not cached by the service worker. Creator device tokens are signed server-side, time-limited, revocable and stored as SHA-256 digests in D1. The dedicated CREATOR_SECRET binding is preferred; the signing key falls back to a domain-separated derivation from the existing AETHER_ENCRYPTION_KEY secret until a dedicated secret is provisioned. The token itself is stored locally by the app and is never embedded in static assets.

Image generation uses Cloudflare Workers AI FLUX.1 schnell as the primary provider, subject to Workers AI free-tier quotas, and Pollinations as a keyless best-effort fallback. Media requests have a D1 daily cap. Video generation is experimental: the public Hugging Face endpoint may require authentication or paid inference credits, so AETHER sends no token and falls back to a four-frame Pollinations storyboard when the endpoint is unavailable. Neither provider is described as unlimited or guaranteed.

The progress accordion reports operational stages and elapsed time only. It never displays private chain-of-thought. Voice mode uses device-provided Web Speech APIs and available speech voices; voice gender, naturalness and availability vary by device and browser.

Self-improvement proposals are restricted to reviewed source/document/test paths, including the exact root WISHLIST.md and Cloudflare public assets. Owner release approval verifies the exact PR head SHA and requires every check run to be completed successfully before merging. A merge to main triggers the existing Cloudflare deployment workflow.

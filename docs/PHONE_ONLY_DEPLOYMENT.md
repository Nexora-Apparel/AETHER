# Phone-Only Deployment Architecture

**Status:** architecture decision; deployment not yet performed  
**Constraint:** ₦0 recurring spend, Android-only operation, no Termux or laptop  
**Repository:** `Nexora-Apparel/AETHER`

## Decision

AETHER must be usable from an Android browser as an installable Progressive Web App (PWA). The phone is a client only; it must not be required to host a Python process or remain awake for task execution.

The candidate zero-cost remote runtime is Cloudflare Workers + Workers Static Assets + D1, with Workers AI as an optional inference provider. This is a deployment target, not a claim that the existing Python service already runs there.

## Why the current Python service cannot simply be published as-is

The current application is a FastAPI/Python modular monolith backed by local SQLite and an in-process worker. Its SQLite file and worker lifecycle assume a persistent single-instance process. A serverless edge Worker has a different runtime and storage model. Publishing only the existing HTML/JS would produce a UI without a functioning authenticated backend.

A real migration must preserve the existing API security invariants and behavior, or explicitly document any temporarily unavailable feature. It must not silently replace durable task execution with a fake chat response.

## Candidate free-tier envelope (verify before launch)

Official Cloudflare documentation currently lists:
- Workers Free: 100,000 requests/day and 10 ms CPU time per invocation.
- D1 Free: 5 million rows read/day, 100,000 rows written/day, and 5 GB total storage.
- Workers AI: 10,000 Neurons/day at no charge on the Free plan; requests stop when the free allocation is exceeded.

These are quotas, not unlimited service guarantees. Limits can change and may be shared across resources in the same account. No paid upgrade or automatic paid fallback is permitted.

References:
- https://developers.cloudflare.com/workers/platform/limits/
- https://developers.cloudflare.com/workers/platform/pricing/
- https://developers.cloudflare.com/d1/platform/pricing/
- https://developers.cloudflare.com/workers-ai/platform/pricing/

## Migration requirements

1. Keep one deployable application boundary (modular monolith); do not split into microservices.
2. Serve the PWA and authenticated API from one origin.
3. Replace local SQLite persistence with D1-backed repositories. Preserve owner scoping, password hashing, session revocation, one-time recovery codes, encrypted task instructions, encrypted memory, approvals, task events, and optimistic concurrency.
4. Use a bounded, durable execution model compatible with request-driven Workers. Long-running work must be resumable and idempotent; never assume an in-process background thread survives between requests.
5. Keep data classification confidential by default. Only public-classified content may be sent to a remote inference provider unless a separate explicit consent and security review changes that rule.
6. Treat Workers AI as optional and quota-limited. The deterministic mock remains available for lifecycle tests. No paid model fallback.
7. Preserve the current Chat / Control / Memory UI and connect it only after endpoint parity tests pass.
8. Keep secrets in provider secret storage, never in Git, frontend assets, query strings, or logs.
9. Add integration tests for bootstrap, login, task creation, status, result retrieval, approvals, memory CRUD, quota exhaustion, and interrupted execution.
10. Verify the deployed HTTPS origin and Android PWA installation before describing AETHER as installable.

## Current verified account discovery

The connected Cloudflare account has an existing unrelated Worker and no D1 database. No AETHER resource has been created or changed as part of this architecture review.


## Authentication and account recovery

Cloudflare Access is the preferred edge authentication layer for the phone-only deployment. It can protect a Worker on its `workers.dev` hostname, including every route on that Worker. The intended sign-in flow is an email one-time PIN restricted to the account owner's email; this avoids running the local scrypt password verifier on the Workers Free CPU budget. AETHER will derive a stable, non-reversible owner key from the validated Access identity and continue enforcing owner scoping in D1.

The Worker must validate the signed `Cf-Access-Jwt-Assertion` (issuer, audience, expiry and signature) before trusting the identity email. It must fail closed if Access is absent or invalid. The Access policy must be attached at the Worker level so preview URLs and alternate Worker hostnames cannot bypass it.

**Manual activation gate discovered:** the connected Cloudflare account currently has Access disabled. Cloudflare's Access API returns `access.api.error.not_enabled` and directs the account owner to enable Access from the dashboard. This is a one-time account activation step; no AETHER Worker or existing Worker has been exposed or modified. Once Access is enabled, the Access application and allowlist policy can be configured through the connected Cloudflare account.

Account recovery will use the same email identity provider. Recovery therefore depends on retaining access to that email account; AETHER will not store a second password or recovery secret that could be used to bypass Access.

## Current Cloudflare implementation state

- D1 database `aether-main` exists in region WEUR; its schema migration has been applied and verified.
- `cloudflare/src/d1.py` provides an async prepared-statement adapter and unit tests.
- `cloudflare/src/main.py` is intentionally only a health-check entrypoint. It does not expose account, task, memory or approval routes.
- The PWA assets are mirrored into `cloudflare/public`; CI checks that they match the canonical FastAPI assets.
- No Worker has been deployed. The health-only scaffold must not be presented as the finished AETHER application.

## Release gates

- [ ] D1 schema and migrations reviewed.
- [ ] Authentication and encryption parity verified.
- [ ] Durable task execution and retry behavior verified.
- [ ] Public-only model routing and hard free-quota stop verified.
- [ ] CI passes.
- [ ] HTTPS deployment smoke tests pass.
- [ ] Android Chrome PWA install and session persistence tested.

Until these gates pass, the current Python implementation remains the reference implementation and the remote PWA is not considered production-ready.

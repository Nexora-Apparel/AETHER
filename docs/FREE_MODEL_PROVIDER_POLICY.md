# Free-model provider integration policy

**Status:** OpenRouter free variants are wired into the local provider router. Groq is approved for a future opt-in adapter only after the account's Free Plan status and privacy settings are verified. Other providers remain gated pending adapter, quota, and privacy verification.

## OpenRouter — enabled for public data only

- API base: `https://openrouter.ai/api/v1`
- Live free quota: `GET /api/v1/key`, field `data.free_model_daily_requests.remaining`.
- Requested model IDs:
  - `z-ai/glm-5.3:free`
  - `nvidia/nemotron-3-ultra-550b-a55b:free`
  - `particle-ai/particle-1:free`
- Every registered ID must end in `:free`; paid aliases are rejected by the factory.
- OpenRouter's current free-variant limit is 50 requests/day and 20 requests/minute for accounts below the paid-credit threshold. Failed attempts count toward the daily limit. The higher daily allowance requires buying credits and is expressly excluded.
- The provider router uses an explicit `allow_free_fallback=True` request flag, a bounded number of fallback models, live free-quota refresh, and retryable-error-only failover. It never adds paid model IDs.
- Remote OpenRouter routes accept public data only. Confidential conversations, personal data, credentials, and private repository content must not be sent through this route.

## Durable quota ledger — implemented in the local worker

- `backend/app/persistence/sqlite_quota.py` provides a provider-neutral SQLite ledger for quota snapshots, request reservations, settlement, reset boundaries, cooldowns, and allowlisted response rate-limit headers.
- The worker reserves capacity transactionally before dispatch. Concurrent workers sharing the same local database cannot reserve beyond the observed remaining allowance.
- Reservations survive process restarts. Successful or ambiguous dispatch outcomes consume capacity; only a known pre-dispatch failure may release a reservation. Unknown outcomes remain reserved.
- New provider observations reconcile earlier reservations, but a newer timestamp alone cannot restore locally spent quota: lagging snapshots are clamped conservatively against outstanding reservations.
- Quota observations expire after a bounded freshness window. Unknown, stale, exhausted, or reset-expired quota fails closed. A reset is never guessed; the adapter must provide an authoritative reset boundary before the ledger will accept rollover.
- OpenRouter's three free model variants share the same account-level quota bucket. The local OpenRouter worker now uses this ledger in the same SQLite database as its task state.
- This adapter is single-host SQLite. Multi-host deployments require a shared transactional quota store before horizontal scaling.
- The ledger is implemented and wired, but its new tests still require a green CI run. It does not yet make Groq eligible: Groq still needs a provider adapter that parses its model-specific headers, performs the initial authorized probe, and verifies account Free Plan/privacy gates.

## Groq — approved for gated Free Plan integration; not yet registered

- Groq's official rate-limit documentation publishes model-specific RPM, RPD, TPM, and TPD limits. The exact limits vary by model and account and must not be copied into a global constant.
- Successful API responses expose `x-ratelimit-limit-requests`, `x-ratelimit-remaining-requests`, `x-ratelimit-reset-requests`, and token-limit headers. HTTP 429 responses may include `retry-after`.
- These headers are observations returned after a request; they do not provide a reliable preflight quota endpoint. A safe adapter therefore needs durable local quota state, conservative reservation before dispatch, header reconciliation after dispatch, and a cooldown after 429. If durable state or headers are unavailable, dispatch must fail closed after the initial explicitly authorized probe.
- **Account-tier gate:** Groq's Developer tier is usage-billed and requires a valid payment method. It is excluded. The Groq adapter must remain disabled unless the account is visibly on the Free Plan and the operator explicitly enables the Free Plan integration. A key alone does not prove that the account is on the Free Plan.
- **Privacy gate:** Groq is not approved for confidential AETHER conversations. Keep it public-data-only until the account's data controls and applicable retention terms have been verified. Do not assume zero data retention by default.
- No billing upgrade, payment method, paid model, or paid fallback may be configured. A quota/rate-limit error must stop or defer the task rather than route to a paid tier.
- Official references: [Groq rate limits](https://console.groq.com/docs/rate-limits), [Groq billing FAQs](https://console.groq.com/docs/billing-faqs).

## Google Gemini API — not enabled for private AETHER data

Google's current unpaid-services terms say prompts and responses may be used to improve Google products and may be read or annotated by human reviewers. Google explicitly says not to submit sensitive, confidential, or personal information to unpaid services. This is incompatible with AETHER's private assistant conversations. It may only be considered for explicitly public, non-sensitive work after region, model, and quota checks.

## NVIDIA NIM — excluded from unattended production routing

NVIDIA Developer Program API access is free for prototyping, research, development, and evaluation. NVIDIA states production use requires an NVIDIA AI Enterprise license. Therefore NIM is not an unattended production fallback for this zero-budget project. It may be used only for local development/evaluation if account terms permit.

## Community and local proxy projects — audited by exact repository

Public GitHub repositories can be inspected, cloned, forked, and adapted without repository-owner permission, subject to the repository license and applicable terms. Public accessibility is not a security audit. A proxy is not an independent inference provider and does not create a free upstream quota.

### Alishahryar1/free-claude-code — local multi-provider router; not integrated

- Repository: [Alishahryar1/free-claude-code](https://github.com/Alishahryar1/free-claude-code).
- The README describes a local FastAPI proxy supporting multiple coding clients and provider adapters, including free, paid, subscription, and local providers. It explicitly says provider free-tier availability and limits are controlled by each provider and may change.
- Current repository license is AGPL-3.0-only, not MIT. If AETHER copies, modifies, or distributes this code or a derivative, AGPL obligations need review. Running an unmodified private copy is distinct from distributing a derivative.
- The current `pyproject.toml` pins Python `==3.14.10` and has a substantial dependency set. This is not a drop-in dependency for AETHER's existing runtime and should not be installed wholesale.
- Candidate use: study its provider-adapter patterns and per-provider rate limiting. Do not import its whole runtime or execute its install scripts blindly. Any provider it connects to must independently pass AETHER's cost and privacy policy.

### kuk-888/aws-quick2api — local AWS Quick OAuth gateway; not integrated

- Repository: [kuk-888/aws-quick2api](https://github.com/kuk-888/aws-quick2api), MIT license, Node.js `>=22.13.0`.
- It is a self-hosted gateway that authenticates to Amazon Quick using OAuth PKCE, browser cookies, or local Outpost credentials. This is not an AWS Bedrock/NVIDIA/Groq free API key and does not establish an independent free inference entitlement.
- Its `.env.example` defaults to loopback binding and `INCOGNITO=true`; remote exposure requires careful admin-password, proxy-trust, and network configuration. Incognito mode is a setting, not a substitute for verifying upstream retention and account terms.
- Candidate use: local-only experimentation after reviewing OAuth/token storage, account terms, update mechanism, and upstream data handling. Do not deploy publicly or place AWS Quick credentials in GitHub Actions, Cloudflare, or AETHER secrets. It is not suitable as a required unattended production provider until its upstream entitlement and terms are verified.

### IngARodriguez/openapis — hosted third-party beta gateway; not approved for AETHER data

- Repository: [IngARodriguez/openapis](https://github.com/IngARodriguez/openapis), MIT license. The repository describes a hosted open-beta endpoint at `api.openapis.online` and instructs clients to use the shared endpoint with a generic `admin` API key.
- This is not a local-only proxy. Prompts and completions are sent to a third-party hosted service; the operator may be able to inspect or retain them. The README itself says the API is in open beta and may not be continuously available.
- Do not send AETHER private conversations, personal data, credentials, source code, or tool outputs to this endpoint. It may be tested only with synthetic/public prompts if independently checked at the time of use. No production routing.

- Promotional-credit gateways are not permanent free inference and are not eligible as unattended $0 providers.
- Unofficial adapters that reuse consumer-account credentials or undocumented internal endpoints remain excluded from production unless upstream terms explicitly permit the use and the credential flow is audited.

## Source directories and gateway projects reviewed

These are discovery references, not trusted runtime dependencies. A directory entry is never proof that a provider is still free or safe for private data.

- [OpenRouter free model collection](https://openrouter.ai/collections/free-models/)
- [OpenRouter live model catalog](https://openrouter.ai/api/v1/models)
- [OpenRouter free-variant rules](https://openrouter.ai/docs/guides/routing/model-variants/free)
- [OpenRouter free-model rate limits](https://openrouter.ai/docs/api_reference/limits)
- [MNFST permanent-free API directory](https://github.com/mnfst/awesome-free-llm-apis)
- [Open Free LLM API directory](https://github.com/open-free-llm-api/awesome-freellm-apis)
- [CYBIRD-D provider directory](https://github.com/CYBIRD-D/FREE-LLM-API-Provider)
- [Cheahjs free API resource mirror/fork](https://github.com/lloydchang/cheahjs-free-llm-api-resources). The original `cheahjs/free-llm-api-resources` repository may be unavailable; do not assume a fork is maintained by the original author.
- [AgentRouter setup gist](https://gist.github.com/adzkii-git/fd0fef30931adf57c5b4c8a6512c1158) and [AgentRouter setup repository](https://github.com/uve12/agentrouter-setup): these describe promotional credits and a third-party gateway, not a permanent, verified $0 inference allowance. Not integrated.
- [Quick2API](https://github.com/kilbertert/quick2api): an unofficial adapter that reuses an Amazon Quick desktop account's credentials and internal service surface. Not integrated; it is not an independent free model provider.

## Operational rules

- No provider is assumed free based solely on its model ID or marketing label.
- No paid model, credit purchase, billing fallback, or card-backed upgrade is allowed.
- Unknown quota, changed pricing, missing authentication, unsupported capabilities, and privacy uncertainty fail closed.
- Provider credentials must be read from environment/secret storage and never logged or committed.

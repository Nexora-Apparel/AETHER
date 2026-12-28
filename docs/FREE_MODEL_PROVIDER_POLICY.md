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

## Community proxies — source review required before use

Public GitHub repositories can be inspected, cloned, forked, and adapted without repository-owner permission when their licenses and terms permit. Public accessibility is not a security or license audit. Each proxy still needs source, license, maintainer, dependency, credential-flow, upstream-provider, and quota review. A proxy is not an independent inference provider and does not create a free quota.

- Promotional-credit gateways are not permanent free inference and are not eligible as unattended $0 providers.
- Unofficial adapters that reuse consumer-account credentials or undocumented internal endpoints are not approved for production.
- The supplied “Free Claude Code Local Proxy” and “OpenAPIs Community Proxy” entries need their exact repository URLs before their identity, license, and implementation can be reviewed; generic `https://github.com` links do not identify a repository.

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

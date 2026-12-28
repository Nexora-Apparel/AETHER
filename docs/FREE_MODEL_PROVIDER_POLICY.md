# Free-model provider integration policy

**Status:** OpenRouter free variants are wired into the local provider router; other providers remain gated pending adapter, quota, and privacy verification.

## OpenRouter — enabled for public data only

- API base: `https://openrouter.ai/api/v1`
- Live free quota: `GET /api/v1/key`, field `data.free_model_daily_requests.remaining`.
- Requested model IDs:
  - `z-ai/glm-5.3:free`
  - `nvidia/nemotron-3-ultra-550b-a55b:free`
  - `particle-ai/particle-1:free`
- Every registered ID must end in `:free`; paid aliases are rejected by the factory.
- OpenRouter's current free-variant limit is 50 requests/day and 20 requests/minute for accounts with less than $10 in lifetime credits. Failed attempts count toward the daily limit. No credits will be purchased to raise the cap.
- The provider router uses an explicit `allow_free_fallback=True` request flag, a bounded number of fallback models, live quota refresh, and retryable-error-only failover. It never adds paid model IDs.
- Remote OpenRouter routes accept public data only. Confidential conversations, personal data, credentials, and private repository content must not be sent through this route.

## Google Gemini API — not enabled for private AETHER data

Google's current unpaid-services terms say prompts and responses may be used to improve Google products and may be read or annotated by human reviewers. Google explicitly says not to submit sensitive, confidential, or personal information to unpaid services. This is incompatible with AETHER's private assistant conversations. It may only be considered for explicitly public, non-sensitive work after region, model, and quota checks.

## Groq — not enabled yet

Groq publishes a Free Plan with model-specific rate limits. The Developer tier requires a payment method and is excluded. A dedicated adapter, authoritative free-plan quota verification, privacy review, and a no-paid-billing configuration are required before registration.

## NVIDIA NIM — excluded from unattended production routing

NVIDIA Developer Program API access is free for prototyping, research, development, and evaluation. NVIDIA states production use requires an NVIDIA AI Enterprise license. Therefore NIM is not an unattended production fallback for this zero-budget project. It may be used only for local development/evaluation if account terms permit.

## Claude-compatible community proxies — not enabled

The original prompt supplied generic `https://github.com` URLs rather than repository-specific URLs. Those links do not identify a project, source tree, maintainer, license, or security posture. No community proxy will be installed or receive private data. A proxy is not a free inference provider by itself; it still requires a legitimate upstream model and quota.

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
- The supplied “Free Claude Code Local Proxy” and “OpenAPIs Community Proxy” entries did not include repository-specific URLs. Their source, license, maintainers, and behavior cannot be identified from a generic `https://github.com` link. Not integrated.

## Operational rules

- No provider is assumed free based solely on its model ID or marketing label.
- No paid model, credit purchase, billing fallback, or card-backed upgrade is allowed.
- Unknown quota, changed pricing, missing authentication, unsupported capabilities, and privacy uncertainty fail closed.
- Provider credentials must be read from environment/secret storage and never logged or committed.

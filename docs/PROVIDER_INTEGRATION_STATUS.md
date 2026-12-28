# Provider integration status — 2026-12-28

This document distinguishes source discovery, adapter support, runtime registration, and verified eligibility. A directory listing is not provider verification.

## Runtime status

| Provider | Adapter/runtime status | Quota ledger | Data policy | Automatic failover |
|---|---|---|---|---|
| OpenRouter free variants | Integrated | Shared account-level bucket | Public only | Yes, explicit opt-in |
| Groq | Not registered | Ledger is available, but no safe authoritative preflight snapshot | Public only until account controls are verified | No |
| Google AI Studio / Gemini unpaid | Not registered | No provider adapter or account-specific quota verification | Excluded from private/confidential prompts under current unpaid-service terms | No |
| NVIDIA NIM | Not registered | No adapter/quota verification | Evaluation only; production license requirement makes it ineligible for unattended $0 routing | No |
| Alishahryar1/free-claude-code | Audited; not installed or launched | No independent upstream quota | Proxy does not change upstream provider privacy/cost | No |
| MNFST, Open Free LLM API, Cheahjs, CYBIRD-D | Discovery sources only | Not applicable | Each listed provider requires independent review | No |

## Why Groq is not enabled yet

Groq's request limits are model- and account-specific. Its documented rate-limit headers are returned with responses; they do not establish a reliable preflight remaining quota. The SQLite ledger cannot safely invent a starting daily allowance. A production-safe adapter must:
1. Require an explicit operator confirmation that the key belongs to Groq's Free Plan, not the billed Developer tier.
2. Require an explicit public-data-only setting until retention and data controls are verified.
3. Bootstrap quota only from a trustworthy, operator-verified model-specific limit/reset or an authorized initial probe whose response headers are captured.
4. Reserve from a provider/model-specific SQLite bucket before dispatch, reconcile remaining/reset headers after dispatch, and cool down on 429.
5. Fail closed on missing headers, unknown reset, stale observations, or ambiguous request outcomes. Never upgrade, purchase credits, or retry against a paid model.

A Groq API key alone is not proof of Free Plan status. Do not add Groq to automatic failover until these gates are implemented and verified.

## Google AI Studio / Gemini

The previously audited unpaid-service terms permit Google to use prompts/responses to improve products and allow human review. This is not acceptable for AETHER's private assistant context. A future isolated public-data-only experiment would need a distinct request classification and explicit opt-in; it must not become a default private-chat fallback.

## NVIDIA NIM

Developer access is suitable for prototyping/evaluation, while NVIDIA's stated production licensing requirement excludes it from unattended production routing under AETHER's $0 constraint. Keep it out of production fallback.

## Local Claude-compatible proxy

The audited `Alishahryar1/free-claude-code` repository is a local multi-provider proxy, not a model or a source of free inference quota. It is AGPL-3.0-only and currently pins Python 3.14.10; wholesale installation is not compatible with AETHER's conservative dependency policy. It can be studied for adapter patterns, but upstream provider terms, credentials, data handling, and quotas still apply. Running a proxy on localhost does not prove that inference is local or free.

AETHER's generic OpenAI-compatible adapter already supports loopback HTTP endpoints and its registry has a distinct `CostClass.LOCAL` for models that genuinely execute on the user's own hardware. The Claude-compatible proxy is not registered in the OpenRouter fallback chain: it may route to remote paid or privacy-incompatible upstreams, so labeling it `LOCAL` would be misleading. It must only be registered after its selected backend is independently identified and classified.

## Exact discovery references audited

- OpenRouter free collection: https://openrouter.ai/collections/free-models/
- Free Claude Code local router: https://github.com/Alishahryar1/free-claude-code
- MNFST: https://github.com/mnfst/awesome-free-llm-apis
- Open Free LLM API: https://github.com/open-free-llm-api/awesome-freellm-apis
- Cheahjs resource mirror/fork: https://github.com/lloydchang/cheahjs-free-llm-api-resources (original may be unavailable; fork maintenance is not assumed)
- CYBIRD-D: https://github.com/CYBIRD-D/FREE-LLM-API-Provider

## Activation policy

No provider becomes eligible merely because it appears in one of these directories. Each integration requires a pinned model ID, explicit free-tier entitlement, documented data classification, authoritative quota semantics, a durable quota bucket, sanitized error mapping, tests, and a no-paid-fallback guarantee. Keys remain in private runtime environment variables and must never be committed or pasted into chat.

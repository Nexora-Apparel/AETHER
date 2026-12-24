# Zero-budget inference provider assessment

**Reviewed:** 2026-12-24  
**Policy:** no payment method, no prepaid credits, no automatic paid fallback.

## Finding: OpenRouter free model variants are the strongest current hosted candidate

OpenRouter documents free model variants whose model IDs end in `:free`. For an account that has purchased fewer than $10 in credits, the published platform cap is 20 requests per minute and 50 requests per UTC day. The account's actual daily remaining count is available from `GET /api/v1/key` in `data.free_model_daily_requests.remaining`. The same endpoint reports the current limit and used count. Free variants do not require buying credits, but provider-side capacity and availability can still vary.

Sources:
- [OpenRouter free-model collection](https://openrouter.ai/collections/free-models/)
- [OpenRouter limits and quota endpoint](https://openrouter.ai/docs/api_reference/limits)

## Candidate model for public-only work

`nvidia/nemotron-3.5-super-vl:free` is currently listed at $0 input/output pricing. Its model page documents tool calling, structured output, text/image/video input, and a 1M-token context window. Its provider availability is not guaranteed.

**Critical data restriction:** the model page explicitly warns users not to submit confidential information or personal data to this free endpoint. It also states that requests are logged for security and service improvement. AETHER must not send personal task history, account credentials, private files, recovery data, or other confidential content to it.

Source: [Nemotron 3.5 Super VL free model page](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free)

## Other candidates excluded from the default zero-budget path

- Cerebras currently describes its $5 trial as time-limited and conditional on adding a verified payment method; it is not a permanent free tier.
  - [Cerebras free-trial and billing terms](https://inference-docs.cerebras.ai/console/account-billing)
- Hugging Face's current pricing documentation says free users receive no included Inference Provider credits.
  - [Hugging Face Inference Provider pricing](https://huggingface.co/docs/inference-providers/main/pricing)

## AETHER integration requirements

1. Keep local inference and deterministic mock execution available without network access.
2. Keep hosted free models disabled until the user supplies a provider API key and explicitly enables the provider.
3. Pin a specific `:free` model ID rather than silently relying on a changing model alias.
4. Query the provider's actual remaining daily quota before dispatch. Fail closed if quota cannot be checked; do not trust a manually typed or stale quota.
5. Serialize dispatch within one router instance and handle provider-side 429 responses; OpenRouter enforces its published 20-requests-per-minute cap for the low-credit free tier.
6. Never route confidential or secret data to public-only free endpoints.

AETHER task classification is persisted and defaults to `confidential`; users can explicitly set `data_class: "public"` when creating a task. The model loop propagates this classification through normal runs and approval recovery. Both the router and remote OpenAI-compatible adapter reject confidential requests for public-only free endpoints. `OpenRouterFreeQuotaClient` reads `free_model_daily_requests.remaining` from `GET /api/v1/key` before every dispatch; the router serializes quota refresh, reservation, and dispatch, and fails closed if the quota cannot be verified. `build_openrouter_free_router` and `build_openrouter_worker` provide the composition path. Automatic content classification is not implemented, so the user must correctly label public tasks.

## Decision

OpenRouter is a viable *optional public-data inference route*, not the default brain for AETHER's personal assistant. Local execution remains the default for private data. No paid fallback, credit purchase, or billing method is required or permitted by this operating policy.

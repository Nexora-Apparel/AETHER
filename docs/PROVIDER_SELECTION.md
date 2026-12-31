# Zero-budget inference provider assessment

**Reviewed:** 2026-12-28  
**Policy:** no payment method, paid credits, paid fallback, or recurring cost. Recheck provider terms and quotas before enabling any route.

## Executive decision

Keep AETHER's existing Cloudflare Workers AI runtime as the cloud chat engine and the local mock/local inference path for development. Keep OpenRouter as an optional, explicitly enabled **public-data-only** route. Do not add Gemini API, Groq, or NVIDIA NIM to the default route at this stage.

## OpenRouter — optional public-only route

OpenRouter's free variants end in `:free`. Current platform limits are 20 requests/minute and 50 requests/day when the account has purchased less than $10 in credits. Failed attempts count against the daily allowance. The daily remaining count can be read from `GET /api/v1/key` in `data.free_model_daily_requests.remaining`; this endpoint does not expose the per-minute counter. Do not purchase credits to increase the allowance.

AETHER already has:
- A pinned `:free` model ID rather than a changing alias.
- A live daily quota probe before each dispatch.
- A serialized quota reservation/dispatch path.
- No automatic paid fallback.
- A public-only data-classification gate.

The current selected free model is `nvidia/nemotron-3.5-super-vl:free`. Keep confidential conversation history, personal memory, credentials, recovery material, and private files off this route. Free model capacity and upstream availability may change.

Sources:
- [OpenRouter free-model collection](https://openrouter.ai/collections/free-models/)
- [OpenRouter rate limits and quota endpoint](https://openrouter.ai/docs/api_reference/limits)
- [Nemotron 3.5 Super VL free model page](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free)

## Google AI Studio / Gemini API — excluded for AETHER's personal data

Google currently offers a free Gemini API tier for selected models, but the free tier has limited model availability and project/model-specific quotas; some projects or models may have zero usable quota. More importantly, Google's current Additional Terms say content submitted under unpaid services, including prompts and generated responses, may be used to improve Google products and may be read or annotated by human reviewers. Google explicitly says not to submit sensitive, confidential, or personal information to unpaid services.

The same Additional Terms describe the API as intended for developers building for professional or business purposes, not consumer use. AETHER is being built as a personal assistant, so this is not an appropriate default provider for its private conversation context. Do not enable this route for personal memory or user chat history.

Sources:
- [Gemini API pricing and free-tier description](https://ai.google.dev/gemini-api/docs/pricing)
- [Gemini API Additional Terms — unpaid services and data use](https://ai.google.dev/gemini-api/terms)

## Groq GPT-OSS 120B — integrated as the first Auto candidate

The owner selected exactly one Groq model: `openai/gpt-oss-120b`. AETHER reads the server-side `GROQ_API_KEY` secret and tries this model first in Auto mode. If Groq is unconfigured, rate-limited, rejects the request, or is unavailable, AETHER continues through the pre-existing Cloudflare Workers AI, Kilo Auto Free, OpenRouter :free, and Pollinations fallback chain. Explicit Groq mode is pinned to this one model and does not silently substitute another Groq model.

**Important cost and privacy boundary:** adding a key does not establish that the Groq account is on a free-only tier. Groq publishes account/model-specific rate limits and paid token pricing; AETHER does not currently have a Groq spend/quota ledger or a verified billing-tier check. Confirm the account's free-tier eligibility and billing settings in the Groq console before using Auto mode. If billing is enabled, requests may incur charges. Prompts and conversation context sent to this route are processed by Groq under its service terms; do not use it for secrets or material you are not willing to send to that provider.

The integration uses one fixed model ID, sends one request per turn, does not retry 429 responses, and falls back without trying alternative Groq models. It does not claim unlimited or guaranteed free availability.

Sources:
- [Groq model documentation](https://console.groq.com/docs/models)
- [Groq rate limits](https://console.groq.com/docs/rate-limits)
- [Groq billing FAQs](https://console.groq.com/docs/billing-faqs)

## NVIDIA NIM — evaluation only, not production

NVIDIA's Developer Program provides access to hosted NIM API endpoints and downloadable NIM microservices for prototyping, research, development, and experimentation. NVIDIA's documentation states that production use requires an NVIDIA AI Enterprise license. Self-hosting also requires suitable GPU infrastructure, which is not a zero-cost assumption.

Therefore NIM is not a production or unattended personal-assistant route under AETHER's current zero-budget constraint.

Source:
- [NVIDIA NIM product FAQ and Developer Program terms](https://docs.api.nvidia.com/nim/docs/product)

## Integration rules

1. Local inference is preferred for confidential data when a suitable local runtime is available.
2. Hosted free endpoints must be explicitly enabled and assigned an accepted data class before use.
3. A provider with unknown cost, unverifiable quota, or unclear data handling is ineligible.
4. Never send private memory, secrets, account recovery data, or confidential files to a public-only endpoint.
5. Never automatically fall back to a paid model or a provider that has not passed the same privacy and quota checks.
6. On quota exhaustion or provider uncertainty, stop or defer the task and report the reason.

## Decision

OpenRouter remains the only currently implemented optional hosted free-model route, restricted to explicitly public tasks. Gemini, Groq, and NVIDIA NIM remain excluded from AETHER's default routing policy. No billing method or credit purchase is required or permitted by this operating policy.

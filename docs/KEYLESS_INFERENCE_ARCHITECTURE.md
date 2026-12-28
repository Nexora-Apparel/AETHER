# AETHER keyless inference architecture

## Runtime contract

The Cloudflare runtime uses the native Workers AI binding configured in cloudflare/wrangler.toml:

```toml
[ai]
binding = "AI"
```

The web/PWA interactive default is Claude Opus 5.5 through the official Puter.js v2 browser SDK. Claude Sonnet 5.5 is the faster Claude tier. The model selector starts on Opus and allows an explicit switch to Sonnet or Cloudflare Workers AI. Puter.js runs in the active browser session; it is not available to headless scheduled jobs.

Cloudflare Workers AI using `@cf/zai-org/glm-4.7-flash` has two roles only:
- Automatic per-turn fallback when the browser cannot load/use Puter Claude or the Claude request fails.
- Headless inference for the 15-minute Cloudflare Cron task runner.

The Cloudflare chat API remains available to the PWA as the fallback path. The Cron runner continues using native `env.AI`. No external model-provider API key is required by these Cloudflare paths. Cloudflare Access identity configuration, D1, and `AETHER_ENCRYPTION_KEY` remain necessary security/runtime configuration.

## Model and zero-cost policy

Puter follows a user-pays account model. Claude default does not mean unlimited or guaranteed-free inference: each user consumes their own Puter allowance and may be offered paid overage. The PWA must disclose that messages/context are sent to Puter and that Claude browser-session turns are not saved in AETHER encrypted D1 history before the first Claude request. Consent refusal must stop the request without silently sending it to another provider. If an actual Claude request fails after consent, the current turn may fall back to Cloudflare and the UI must identify that fallback.

Cloudflare currently publishes a shared 10,000-Neuron/day free allocation; excess usage requires a paid Workers plan. This is a hard ceiling, not unlimited inference. GLM-4.7 Flash can consume the daily allocation quickly. Keep the fallback/headless path bounded and fail closed when Workers AI quota is exhausted. Do not silently switch to paid models or retry after the account-level free quota is spent. Qwen2.5 Coder 32B and Llama 3.3 70B are not automatic defaults because their published pricing is token-based.

The browser Claude path is the interactive engine for ordinary conversation, planning, and coding prompts in the PWA. The Cloudflare Cron runner remains the only headless model execution path in this deployment.

## Pollinations status

Pollinations is not registered as a keyless provider. Current generation requests require a secret key; a publishable app key is only an OAuth client identifier. Do not add a fictitious anonymous quota bucket, embed a secret in the PWA, or send private AETHER conversations to an unauthenticated public proxy. Reconsider only after a documented user-authorized OAuth flow and separate D1 rate/budget controls exist.

## Secrets and boot

The Cloudflare Worker must boot without external model-provider API keys. It still requires Cloudflare Access settings, D1, and the AETHER encryption secret for encrypted chat/task persistence. Those are not model API keys. The local ASGI factory now boots without OPENROUTER_API_KEY. In that mode it is API-only and does not start a local model worker; local queued tasks therefore remain queued. If an OpenRouter key is explicitly configured, the optional local worker still requires its encrypted-checkpoint key. Cloudflare Cron remains the hosted keyless background inference path.

## Verification checklist

- [ ] wrangler.toml contains the native AI binding.
- [ ] Cloudflare chat and Cron continue using env.AI.
- [ ] PWA defaults to Claude Opus 5.5; Sonnet is the fast Claude tier.
- [ ] Claude calls require user-pays disclosure and remain browser-session-only.
- [ ] Cloudflare is used only for automatic interactive fallback and headless Cron; quota exhaustion fails closed.
- [ ] Pollinations is not enabled without a valid user-authorized key.
- [ ] CI validates Python, PWA JavaScript syntax, assets and configuration.
- [ ] Live Workers AI and Puter account tests are performed only by the account owner; no credentials are shared in chat.
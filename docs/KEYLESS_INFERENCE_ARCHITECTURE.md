# AETHER keyless inference architecture

## Runtime contract

The Cloudflare runtime uses the native Workers AI binding configured in cloudflare/wrangler.toml:

```toml
[ai]
binding = "AI"
```

Interactive server-side chat and scheduled background tasks call env.AI. The current server-side default remains @cf/zai-org/glm-4.7-flash. No OpenRouter, Gemini, Groq, NVIDIA or Pollinations generation API key is required by this Cloudflare runtime. The encryption key used to protect D1 conversation/task data and Cloudflare Access identity configuration are security secrets, not model-provider API keys, and remain required.

## Model and zero-cost policy

Do not select @cf/qwen/qwen2.5-coder-32b-instruct or @cf/meta/llama-3.3-70b-instruct-fp8-fast as automatic defaults. Cloudflare currently publishes token-based pricing for both; a native binding removes credential management, not usage charges. The daily 10,000-Neuron free allocation is shared usage, not an unlimited per-model allowance. Keep the existing GLM-4.7 Flash path and fail closed when Workers AI reports quota exhaustion. Never retry another model after the daily account quota is spent.

## Optional Puter.js browser driver

The PWA loads the official Puter.js v2 SDK and includes the required Powered by Puter attribution. The model IDs use the documented `claude-sonnet-5-5` and `claude-opus-5-5` identifiers. The user may explicitly choose Claude Sonnet 5.5 or Opus 5.5 from the model selector. This path runs only in the browser and does not require an AETHER-held API key. It invokes Puter's user-pays account model; each user is responsible for their own allowance and any overage they authorize. It requires explicit confirmation before chat content is sent to Puter. It does not silently fall back from Cloudflare to Puter. Browser-only turns remain in the current page session and are not stored in AETHER encrypted D1 history.

Switching back to Cloudflare starts a fresh server-persisted conversation to avoid mixing unsaved browser-only turns with D1 history.

## Pollinations status

Pollinations is not registered as a keyless provider. Current generation requests require a secret key; a publishable app key is only an OAuth client identifier. Do not add a fictitious anonymous quota bucket, embed a secret in the PWA, or send private AETHER conversations to an unauthenticated public proxy. Reconsider only after a documented user-authorized OAuth flow and separate D1 rate/budget controls exist.

## Secrets and boot

The Cloudflare Worker must boot without external model-provider API keys. It still requires Cloudflare Access settings, D1, and the AETHER encryption secret for encrypted chat/task persistence. Those are not model API keys. The local ASGI factory now boots without OPENROUTER_API_KEY. In that mode it is API-only and does not start a local model worker; local queued tasks therefore remain queued. If an OpenRouter key is explicitly configured, the optional local worker still requires its encrypted-checkpoint key. Cloudflare Cron remains the hosted keyless background inference path.

## Verification checklist

- [ ] wrangler.toml contains the native AI binding.
- [ ] Cloudflare chat and Cron continue using env.AI.
- [ ] PWA default remains Cloudflare; Puter requires explicit user selection.
- [ ] Puter model calls do not persist or imply D1 persistence.
- [ ] Cloudflare daily quota exhaustion does not trigger paid-model fallback.
- [ ] Pollinations is not enabled without a valid user-authorized key.
- [ ] CI validates Python, PWA JavaScript syntax, assets and configuration.
- [ ] Live Workers AI and Puter account tests are performed only by the account owner; no credentials are shared in chat.
# AETHER live inference and quota architecture

## Live interactive chat

Authenticated interactive requests use this provider order:

1. OpenRouter free variants, only when the Worker secret `OPENROUTER_API_KEY` is present:
   - `z-ai/glm-5.3:free`
   - `nvidia/nemotron-3-ultra-550b-a55b:free`
   - `particle-ai/particle-1:free`
2. Cloudflare Workers AI, using Qwen2.5 Coder for coding prompts and Llama 3.3 70B for general prompts.
3. Pollinations only when a separate `POLLINATIONS_API_KEY` secret is explicitly configured. Pollinations generation requires a user secret key and uses that key's balance/budget; it is not a keyless or guaranteed-free service. Without that secret, Cloudflare is the final fallback.

OpenRouter requests use the OpenAI-compatible Chat Completions API and the `HTTP-Referer: https://workers.dev` and `X-Title: AETHER` headers. No API key is sent to the browser or written to D1.

## D1 OpenRouter request budget

The `openrouter_daily_budget` table enforces a global 48-attempt reservation cap per UTC day. Each upstream model attempt reserves one slot atomically before network I/O. Failed attempts remain counted conservatively because OpenRouter states failed attempts count toward its free-model daily allowance. The cap leaves two requests below the provider's currently published 50/day free tier. OpenRouter also applies a 20 requests/minute limit; D1 daily accounting does not replace provider-side throttling.

A 429, 401 or 402 immediately stops OpenRouter attempts for that turn and falls back to Cloudflare. Other model/provider failures can advance to the next pinned free model, each with a separate D1 reservation. D1 quota errors fail closed to Cloudflare.

## Scheduled Cron isolation

The 15-minute scheduled task runner imports no OpenRouter or Pollinations provider. It calls only the native Cloudflare `env.AI` binding:
- `@cf/qwen/qwen2.5-coder-32b-instruct` for coding-oriented tasks.
- `@cf/meta/llama-3.3-70b-instruct-fp8-fast` for other tasks.

The periodic memory summarization path also uses Cloudflare Workers AI. Background Cron therefore cannot consume OpenRouter requests.

## Secret setup

Set the key through Cloudflare Worker secrets, not `[vars]`:

```bash
cd cloudflare
wrangler secret put OPENROUTER_API_KEY
```

Optional Pollinations setup is separate and balance-backed:

```bash
wrangler secret put POLLINATIONS_API_KEY
```

Do not configure Pollinations unless its account/key budget has been explicitly reviewed. Keep local `.env.example` placeholders empty.

## Limits and privacy

OpenRouter documents 50 free-variant requests/day and 20/minute for accounts below its purchased-credit threshold. The app's 48-attempt limit is a conservative application cap, not a guarantee that a model endpoint is available. Free-model capacity, per-model availability and external key usage can still cause 429/5xx responses; AETHER falls back without charging a paid OpenRouter model.

Pollinations requires a secret key for generation; free model availability is still subject to eligible balance and model/key limits. It must never be described as unlimited or anonymous.

Cloudflare Workers AI has a finite daily free Neurons allocation. If that quota is exhausted and no Pollinations secret is configured, AETHER returns a controlled service-unavailable response rather than silently using a paid provider.

## Validation

- [ ] D1 migration `0011_openrouter_live_quota` applied.
- [ ] OpenRouter key exists only as a Cloudflare Worker secret.
- [ ] D1 reservation tests prove 48/day atomic cap and UTC reset.
- [ ] Cron model selection remains Cloudflare-only.
- [ ] Interactive 429 and quota exhaustion fail over to Cloudflare.
- [ ] Pollinations is skipped unless its separate secret exists.


## Idle Cron and browser-native voice

Before the scheduled runner touches the Workers AI binding, each 15-minute invocation performs a D1-only preflight. The query requires a task input row owned by the same task owner, a runnable lifecycle state, and no unexpired lease. If no such task exists, the invocation exits without calling a model and consumes zero Workers AI Neurons. Expired planning/running leases remain eligible for recovery.

The PWA Voice Mode uses the browser's native `SpeechRecognition`/`webkitSpeechRecognition` and `speechSynthesis` APIs. It sends only the recognized text through the normal chat path; microphone audio is not uploaded to AETHER and does not consume OpenRouter requests or Workers AI Neurons. Replies are spoken locally after stripping Markdown formatting. Browser support and speech-service behavior vary; some browsers use an OS/browser speech service and may require an internet connection. This is zero AETHER inference-token cost, not a guarantee of fully offline speech recognition.

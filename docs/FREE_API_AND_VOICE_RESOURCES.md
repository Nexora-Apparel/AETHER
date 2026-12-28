# AETHER free inference and voice resources

This registry is a reference list, not a promise that every third-party endpoint is permanently free or available.

| Resource | Reference URL | Operational policy |
|---|---|---|
| OpenRouter free model catalogue | https://openrouter.ai | Only models explicitly marked `:free` may be routed. Provider congestion and rate limits are expected. |
| Free Claude Code local router | https://github.com | Generic GitHub root supplied; exact repository has not been pinned. Not an inference endpoint. |
| MNFST Awesome Free LLM APIs | https://github.com/mnfst/awesome-free-llm-apis | Community-maintained directory; provider limits and free tiers must be rechecked at source. |
| Open Free LLM API Directory | https://github.com | Generic GitHub root supplied; exact repository has not been pinned. |
| Cheahjs Free LLM API Resources | https://github.com/cheahjs/free-llm-api-resources | Community-maintained directory; provider limits and free tiers must be rechecked at source. |
| CYBIRD-D Free LLM API Provider List | https://github.com/CYBIRD-D/FREE-LLM-API-Provider | Community-maintained directory; provider limits and free tiers must be rechecked at source. |

## Production routing policy

- **Auto:** Cloudflare Workers AI for everyday conversation; OpenRouter `:free` models for substantive coding, debugging, implementation, and architecture requests. OpenRouter failure falls back to Cloudflare.
- **Cloudflare:** Every request uses `@cf/meta/llama-3.3-70b-instruct-fp8-fast`. It does not reserve OpenRouter quota and does not use optional third-party providers.
- **OpenRouter:** Tries the configured `:free` models in priority order. HTTP 429/401/402 returns immediately to Cloudflare; transport and server errors may try the next model. Existing D1 quota cap remains 48 reservations/day as a safety buffer below the nominal 50-request target.

## Voice

Voice mode uses `SpeechRecognition` / `webkitSpeechRecognition` and `speechSynthesis` from the browser. AETHER does not upload microphone audio to its inference API. Recognition may be backed by a browser/vendor service and may require internet connectivity; this is not guaranteed offline voice processing. Markdown is stripped before speech output.

## Verification status

The generic GitHub links above are intentionally not labelled as verified project repositories. Pin exact repository URLs and review their license, provider terms, data handling, and free-tier limits before adding any provider to production routing. No new external inference provider is enabled by this registry.

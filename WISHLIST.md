# AETHER Feature Wishlist

This is AETHER's owner-visible engineering wishlist, not a claim of sentience or independent authority. Items are capability proposals grounded in observed limitations and require Yusuf Humphrey's approval before consequential implementation.

## Planned priorities

1. **Reliable mobile app shell** — standalone Android installation, offline shell caching and resilient local chat history.
2. **Creator device authentication** — signed, expiring and revocable device sessions with server-side verification.
3. **Media studio** — best-effort free image generation and experimental video generation with storyboard fallback and strict resource caps.
4. **Transparent task activity** — real progress events and elapsed-time indicators without exposing private internal reasoning.
5. **Owner-controlled releases** — test-gated self-improvement pull requests and explicit in-app approval before merge and deployment.
6. **Voice experience** — hands-free speech loop, selectable device voices and accessible controls.

## Operating rules

- Zero-cost only: no paid API, subscription, inference credit or infrastructure.
- Free-tier quotas and third-party availability are finite; never describe them as unlimited.
- No secret, token or owner credential may be stored in browser-readable source or committed files.
- No code may merge or deploy without an explicit owner action.
- A generated proposal is untrusted until independent tests and owner review pass.

 
## Scheduled owner-priority coding
The self-improvement cycle reads this file and GOALS.md at a pinned Git commit, chooses one eligible source/test pair from a strict allowlist, generates at most one small patch, validates existing tests and a new regression test, and opens a separate pull request. It checks every 15 minutes but the zero-cost D1 budget currently limits it to one cycle per UTC day. All merges and production deployments remain owner-approved.

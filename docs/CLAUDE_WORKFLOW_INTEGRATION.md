# Claude interactive workflow integration

## Request lifecycle

1. The authenticated PWA calls `POST /v1/assistant/context`. The Worker verifies the Cloudflare Access JWT and configured owner identity, then returns only that owner's recent encrypted chat messages, rolling conversation summary, personal memory, GOALS.md catalog/progress, task metadata, and registered plugin manifests/installation state.
2. The browser includes this bounded context in a Puter.js Claude Opus 5.5 or Sonnet 5.5 request. The first-use disclosure explains that relevant context is sent to Puter and that Puter uses the signed-in user's allowance. The disclosure also explains that Claude turns are stored in AETHER encrypted D1.
3. Claude may request only the explicitly declared `aether_*` tools. The browser dispatches them to same-origin authenticated Worker routes; it never receives D1 credentials, encryption keys, plugin configuration ciphertext, task instructions, task results, or provider secrets.
4. The Worker re-verifies owner identity for every request. D1 queries are owner-scoped. Plugin actions are matched to the in-process allowlist, argument schemas, enabled installation, granted permissions, and (where declared) an expiring one-time approval bound to the exact argument hash.
5. Every state-changing tool proposal is confirmed by the owner in the PWA before the API request. Declining produces a tool result and performs no mutation. Goal changes use optimistic versions. Task instructions and chat turns are encrypted before D1 persistence.
6. After Claude responds, `POST /v1/assistant/turn` saves the user/assistant pair through the existing AES-GCM chat repository. If persistence fails, the UI tells the owner that the response was not saved. Switching between Claude Opus, Claude Sonnet and Cloudflare keeps the same D1 conversation ID, so history continuity is preserved across engines.

## Connected surfaces

- **Persistent D1 memory:** Claude context loads the owner's personal memory and chat-scoped summary; Claude turns are saved to the existing encrypted chat history. The `aether_update_conversation_summary` tool stores a concise conversation-only summary for long discussions. The `aether_save_memory` tool appends a cross-chat durable note only after owner confirmation. Memory deletion controls remain unchanged.
- **GOALS.md:** the strategic goal catalog is mirrored into owner-scoped `project_goals` rows by migration `0009_assistant_workflow`. The D1 status is versioned and can be changed only after confirmation. Runtime status does not silently rewrite the GitHub file.
- **Intent parser:** `intent_parser.py` emits conservative hints for explicit queue, memory, and goal-status language. It never performs an action; Claude function calls and owner-confirmed API requests remain authoritative.
- **Plugins:** `GET /v1/plugins` exposes only registered manifests and installation state. The owner can enable/disable a registered plugin through a confirmed tool. The action endpoint checks the registry, argument schema, installation, permissions, and approval repository. Only the built-in calculator is currently registered; this does not connect arbitrary third-party plugins.
- **Background tasks:** `aether_queue_task` asks for confirmation of the exact instruction, then calls the existing encrypted task-creation route. Claude can refresh task status, ask before cancellation/resume, and retrieve a completed result only after separate confirmation that the artifact may be sent to Puter. Cron still uses Workers AI and its existing bounded daily budget. The current headless runner produces encrypted text artifacts only; it cannot edit GitHub code, execute tests or deploy.

## Security and failure behavior

- All new routes use the same Cloudflare Access JWT and configured owner verification as existing APIs.
- Conversation IDs are checked against the authenticated owner before saving.
- No plaintext task instructions or task results are included in the Claude context response.
- Model tool calls are proposals, not authorization. State changes require owner confirmation; plugin writes additionally require manifest permissions and explicit plugin approval when declared.
- Tool calls run sequentially with a six-call per-turn ceiling. If an approved state-changing action completes and Claude subsequently fails, the PWA does not automatically replay the turn through Cloudflare, avoiding duplicate side effects.
- Claude fallback to Cloudflare remains available only when no state-changing tool completed in the failed turn.
- No model API key, Cloudflare secret, D1 binding or encryption key is exposed to the browser.

## Current limits

- The PWA does not yet support arbitrary third-party plugin installation or remote plugin code.
- The Cron task worker creates text artifacts only. A real coding executor must be a separate reviewed stage with branch-only writes, sandboxed tests, and draft PR creation.
- Goal progress is mirrored in D1; the repository's GOALS.md descriptions remain the source catalog and are not dynamically rewritten by the Worker.
- Live Puter authentication, tool calling on Android, deployed migration, and real D1 round-trip tests require owner device testing after the PR chain is merged and deployed.


## Canonical creator identity and access

AETHER's canonical identity is stored in the `assistant_creator_profiles` D1 table and seeded as AETHER, created and owned by Yusuf Humphrey. Creator recognition is not based on a display name, localStorage value, or user claim. Every protected route first validates the Cloudflare Access JWT and requires an exact normalized match with `ACCESS_OWNER_EMAIL`. The verified identity is returned by `/v1/me` and included in Claude context. The application is currently private and owner-only; anonymous visitor access is not implemented.

No additional `CREATOR_SECRET` is required. A second passphrase would duplicate the Cloudflare Access identity boundary and introduce a reusable browser credential. Do not store a creator passphrase or access token in localStorage.

Claude Opus/Sonnet receive the same canonical identity and honest, neutral, logical evaluator rule as the Cloudflare GLM fallback. Claude context continues to include encrypted D1 memory, conversation summaries, goal progress, task metadata, and registered plugin manifests. The Cron runner remains a bounded encrypted-text-artifact worker. GitHub PR review is not available as an active Worker capability until a GitHub integration is connected; no claim of PR access should be made.

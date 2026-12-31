# AETHER Cloudflare deployment

The production Worker is deployed from the repository's `main` branch by `.github/workflows/cloudflare-deploy.yml`.

## Required GitHub Actions secret

- `CLOUDFLARE_API_TOKEN`: account-scoped token with Workers Scripts Edit, D1 Read, and Account Settings Read permissions.

## Runtime secrets

- `AETHER_ENCRYPTION_KEY`: base64-encoded 32-byte key configured on the deployed Worker. Never commit this value.
- `GROQ_API_KEY`: optional server-side Groq credential for the pinned `openai/gpt-oss-120b` route. Never commit or expose this value.

## Verification

After deployment, verify `/healthz`, then authenticate through Cloudflare Access and verify `/v1/me` before creating any tasks. Task instructions must remain encrypted at rest in D1.

## 2026-12-31 release

- Research provenance prerequisite and unified capability registry are merged to `main`.
- Groq GPT-OSS 120B is registered as the first Auto candidate when `GROQ_API_KEY` is configured; existing fallback providers remain enabled.
- The production Worker secret binding for `GROQ_API_KEY` was confirmed present by name only. Its value was not read or disclosed.

# AETHER Cloudflare deployment

The production Worker is deployed from the repository's `main` branch by `.github/workflows/cloudflare-deploy.yml`.

## Required GitHub Actions secret

- `CLOUDFLARE_API_TOKEN`: account-scoped token with Workers Scripts Edit, D1 Read, and Account Settings Read permissions.

## Runtime secret

- `AETHER_ENCRYPTION_KEY`: base64-encoded 32-byte key configured on the deployed Worker. Never commit this value.

## Verification

After deployment, verify `/healthz`, then authenticate through Cloudflare Access and verify `/v1/me` before creating any tasks. Task instructions must remain encrypted at rest in D1.

# AETHER Zero-Budget Operating Plan

**Constraint:** AETHER must be designed and developed without requiring the owner to pay for subscriptions, API credits, hosting, inference, storage, or a dedicated computer. A service described as free must be checked against its current terms and limits before use.

This is a hard product constraint, not a temporary preference.

## 1. Cost policy

- Default maximum permitted model spend: **0**.
- Paid models, paid API endpoints, paid hosting, and paid storage are disabled by default.
- A free trial is not a free tier. A promotional credit is not a durable operating plan.
- Open-source software and open model weights do not make compute, bandwidth, or electricity free.
- Never silently fall back from a free model to a paid model.
- Never create a billable resource or enable a paid plan automatically.
- Record provider, model, quota source, quota observation time, and any known usage limits.
- If cost or quota is unknown, treat it as unavailable under strict zero-budget routing.
- If all free quota is exhausted, pause model-dependent work, use deterministic local logic where possible, or wait for a quota reset. Do not incur charges.

## 2. Preferred development stack

| Area | Zero-budget-first choice | Important limit |
|---|---|---|
| Source control | Public GitHub repository | Public code is visible; never commit secrets |
| CI | GitHub Actions on a public repository | Usage and fair-use limits still apply |
| Backend tests | Python standard library | No paid test infrastructure required |
| API framework | FastAPI when backend implementation begins | Runtime hosting is a separate cost question |
| Database | SQLite for local/single-user development | Not a substitute for durable multi-instance production storage |
| Production database | Only a currently free tier with verified limits, or self-hosted where hardware exists | Free tiers can change, sleep, or impose storage/egress limits |
| Model inference | Verified free quotas or local inference | Free quotas are limited; local inference needs capable hardware |
| Android client | Kotlin + Jetpack Compose | Android build/signing and device testing still require a suitable environment |
| Browser automation | Open-source tools in a controlled local environment | Browser sessions and remote compute may cost money |

These are candidate choices, not claims that every service is currently free or available in every region.

## 3. Model routing rules

A model can enter the zero-budget route only when all of the following are true:

1. Its current cost class is explicitly recorded as free.
2. The free allowance has been verified against current provider terms.
3. Remaining quota is known and greater than zero.
4. The model supports the task's required capabilities.
5. The requested data classification is allowed by the provider's privacy and retention terms.
6. No paid fallback is configured.

Unknown quota is not unlimited quota. A free signup is not proof of free inference. Model registry metadata must be refreshed and timestamped before routing.

## 4. Data and storage rules

- Keep private user data local by default until an explicitly selected storage target is configured.
- Encrypt sensitive data before remote storage; do not rely on a provider's transport encryption as the only protection.
- Never upload secrets, credentials, private keys, or vault master keys to public repositories or model prompts.
- Provide export and deletion paths so the user is not locked into a free provider.
- Explain that local-only data can be lost if the device is lost or damaged.
- Do not promise unlimited cloud storage, unlimited offline playback, or upload without network access.

## 5. Runtime behavior when free resources fail

| Condition | Required behavior |
|---|---|
| API quota exhausted | Stop requests; expose reset/limit information if known |
| Provider outage | Retry within bounded limits, then use another verified free provider or pause |
| All providers unavailable | Preserve task state and wait; do not invent results |
| Hosting sleeps or is unavailable | Preserve recoverable state and explain downtime |
| Storage quota full | Stop writes safely; never delete user data to make room automatically |
| Network unavailable | Continue only tasks that can genuinely run locally |
| Cost status unknown | Fail closed; do not make a billable request |

## 6. Human approval boundaries

Zero budget does not remove authorization requirements. Explicit approval remains required before actions that can spend money, delete or overwrite important data, expose private information, publish externally, or change account security.

## 7. Acceptance criteria

- Unit tests run without paid services, credentials, or network access.
- No secrets are required for the default development path.
- The default routing policy rejects paid, unknown-cost, unverified, and exhausted-quota models.
- No automatic paid fallback exists.
- Every external service integration documents its free-tier limits and data handling.
- AETHER remains usable for deterministic tasks when every model provider is unavailable.

## 8. Operational truth

AETHER can be engineered with zero software spend for its initial development path. It cannot honestly guarantee unlimited hosted inference, unlimited cloud storage, or zero data/electricity costs. Those are physical and provider-side constraints, not problems that architecture can erase.

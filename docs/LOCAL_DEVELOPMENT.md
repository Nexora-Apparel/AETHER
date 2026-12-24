# Local Development — ₦0 Operating Mode

AETHER's first usable backend is designed to run locally. This avoids a paid VPS,
database subscription, hosted inference API, or cloud storage requirement during
development. It is a development setup, not an always-online cloud service.

## Requirements

- Python 3.11 or newer.
- Git.
- A terminal (Linux, macOS, Windows WSL, or Android Termux).
- No API key is required for the mock provider or the current account/task API.

The first clone and dependency installation require an internet connection. After
installation, the account and task API can run locally without an internet
connection. GitHub Actions is used for free CI on this public repository.

## Install

Clone the public repository and install its small Python dependencies:

```bash
git clone https://github.com/Nexora-Apparel/AETHER.git
cd AETHER
python -m venv .venv
```

Activate the environment:

```bash
# Linux / macOS / Termux
source .venv/bin/activate

# Windows PowerShell
.venv\\Scripts\\Activate.ps1
```

Install the backend and test dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -e '.[dev]'
```

## Configure the first account

Copy the safe template to a local, ignored `.env` file, then replace the bootstrap placeholder with a high-entropy secret. The launcher loads this local file automatically:

```bash
cp .env.example .env
nano .env
```

Generate a high-entropy bootstrap secret:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set it in the local `.env` file or current shell. Do not paste it into GitHub, source files, issues, screenshots, or chat logs.

```bash
export AETHER_BOOTSTRAP_TOKEN='paste-generated-secret-here'
export AETHER_DB_PATH='data/aether.sqlite3'
```

On PowerShell, use:

```powershell
$env:AETHER_BOOTSTRAP_TOKEN = 'paste-generated-secret-here'
$env:AETHER_DB_PATH = 'data/aether.sqlite3'
```

Start the API on loopback only:

```bash
bash scripts/run_local.sh
```

The default bind address is `127.0.0.1`; it is intentionally not exposed to
your Wi-Fi network or the public internet.

## Bootstrap and login

In a second terminal, call the first-account endpoint. Replace the token and
password locally; never commit the values.

```bash
curl -X POST http://127.0.0.1:8000/v1/auth/bootstrap \
  -H "Content-Type: application/json" \
  -H "X-Aether-Bootstrap-Token: $AETHER_BOOTSTRAP_TOKEN" \
  -d '{"email":"owner@example.com","password":"choose-a-long-unique-password"}'
```

Save the returned recovery codes offline. They are only displayed once. Then
log in:

```bash
curl -X POST http://127.0.0.1:8000/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"owner@example.com","password":"choose-a-long-unique-password"}'
```

Use the returned bearer token in the `Authorization: Bearer <token>` header
for task endpoints. Session tokens expire after 12 hours; the refresh endpoint
rotates the token and invalidates its predecessor.

## Android / Termux notes

Termux can host the Python backend on the same Android device without root or a
paid server. Install Termux from a trusted official distribution source, then:

```bash
pkg update
pkg install python git
git clone https://github.com/Nexora-Apparel/AETHER.git
cd AETHER
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
```

Generate and export the bootstrap token as described above, then start the
server with `bash scripts/run_local.sh`. Keep the server bound to
`127.0.0.1`. Android may stop background processes to save battery; this
local server is not an always-on cloud service.

## Zero-budget guarantees and limits

- Default inference for development is the deterministic mock provider; it
  requires no API key and sends no prompt to a third party.
- The current account and task API uses local SQLite.
- No paid API fallback is permitted by the zero-budget model-routing policy.
- A free account or open model does not guarantee free inference, hosting,
  storage, bandwidth, or electricity.
- Local SQLite is single-instance development storage, not a multi-device sync
  database and not a backup.
- The encrypted private vault, background worker, Android app, and production
  hosting are not yet implemented.
- Do not expose this API to the public internet. Public deployment requires
  HTTPS, trusted-proxy-aware rate limiting, abuse monitoring, email verification,
  production persistence, backups, and a security review.

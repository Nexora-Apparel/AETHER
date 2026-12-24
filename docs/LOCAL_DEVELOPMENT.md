# Local Development — ₦0 Operating Mode

AETHER's first usable backend is designed to run locally. This avoids a paid VPS,
database subscription, hosted inference API, or cloud storage requirement during
development. This is a development setup, not an always-online cloud service.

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
curl -X POST http://127.0.0.1:8000/v1/auth/bootstrap \\
  -H "Content-Type: application/json" \\
  -H "X-Aether-Bootstrap-Token: $AETHER_BOOTSTRAP_TOKEN" \\
  -d '{"email":"owner@example.com","password":"choose-a-long-unique-password"}'
```

Save the returned recovery codes offline. They are only displayed once. Then
log in:

```bash
curl -X POST http://127.0.0.1:8000/v1/auth/login \\
  -H "Content-Type: application/json" \\
  -d '{"email":"owner@example.com","password":"choose-a-long-unique-password"}'
```

Use the returned bearer token in the `Authorization: Bearer <token>` header
for task endpoints. Session tokens expire after 12 hours; the refresh endpoint
rotates the token and invalidates its predecessor.

## Local worker runtime

The asynchronous worker is a library component at this stage, not a separately
deployed daemon or a public API endpoint. A trusted application entry point can
construct it with the same SQLite task repository and an explicitly registered
handler:

```python
import asyncio
import os
from datetime import timedelta

from backend.app.persistence.sqlite_tasks import SQLiteTaskRepository
from backend.app.tasks.state import TaskStatus
from backend.app.tasks.worker import TaskWorker, WorkerConfig


async def trusted_handler(task):
    # Replace with reviewed, bounded application logic.
    # Do not execute model-generated Python or shell here.
    print(f"Processing task {task.task_id}: {task.title}")
    return TaskStatus.SUCCEEDED


async def main():
    repository = SQLiteTaskRepository(
        os.environ.get("AETHER_DB_PATH", "data/aether.sqlite3")
    )
    worker = TaskWorker(
        repository,
        trusted_handler,
        WorkerConfig(
            worker_id="local-worker",
            lease_ttl=timedelta(minutes=2),
            heartbeat_interval=20,
        ),
    )
    stop_event = asyncio.Event()
    try:
        await worker.run_forever(stop_event)
    finally:
        stop_event.set()


if __name__ == "__main__":
    asyncio.run(main())
```

The worker claims one task at a time, renews its lease while the handler runs,
and stops the handler if the lease is lost. A handler may return
`SUCCEEDED`, `WAITING_FOR_APPROVAL`, or `WAITING_FOR_RESOURCE`. Exceptions
are recorded as failures. Cancellation attempts to pause the task when the
worker still owns its lease.

Lease expiry provides at-least-once recovery, not exactly-once execution. A
handler that performs an external write must use an idempotency key or an
approval/reconciliation step: it may be invoked again after a crash. The worker
is not an OS/container sandbox and is safe only with trusted registered handlers.
SQLite remains single-instance local storage; do not run multiple independent
worker processes against this design as if it were distributed coordination.

## Encrypted agent checkpoints

The optional checkpoint repository uses AES-256-GCM through the maintained
`cryptography` package. Conversation payloads are encrypted before SQLite
storage, and task ID, owner ID, and checkpoint version are authenticated as
associated data. The key is never written to the database.

Generate a key locally after installing the project:

```bash
python -c "from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key; print(generate_checkpoint_key())"
```

Place the generated value in the ignored local `.env` file as
`AETHER_CHECKPOINT_KEY`. Keep a separate offline backup of this key. If it is
lost, encrypted checkpoints cannot be decrypted; there is no provider-side
recovery. Never commit the key, include it in screenshots, or send it in chat.
Do not enable checkpoint persistence until the key has been backed up safely.

The encrypted checkpoint repository is wired into `AgentTaskHandler` and the
local mock-worker ASGI entry point. The authenticated API can return completed
assistant results only to the owning account. Key rotation and a user-facing
recovery workflow for lost checkpoint keys remain outstanding.

## Starting an injected worker with FastAPI

`create_app(worker=...)` now manages an injected worker through FastAPI's
lifespan. It starts the polling loop on startup and requests cooperative
cancellation on shutdown; an active task is paused when its lease is still
valid. The default module-level app deliberately has no worker until a local
provider and handler are explicitly configured.

A phone-first smoke-test launcher is available:

```bash
bash scripts/run_local_mock_worker.sh
```

It loads the ignored local `.env`, validates the bootstrap token and checkpoint
key, and binds Uvicorn to `127.0.0.1` only. It uses
`MockModelProvider`, which returns a fixed response to verify task creation,
worker execution, encrypted checkpoint persistence, and shutdown. It is not a
real reasoning model and should not be represented as the finished AETHER
agent.

The integration test suite exercises this lifecycle. A local application can
construct `AgentTaskHandler` with `ModelAgentLoop`, the encrypted
`AgentCheckpointStore`, and the same `SQLiteApprovalRepository`, then pass a
`TaskWorker` to `create_app`. The worker, task repository, approval repository,
and checkpoint repository must all use the same SQLite database file.

For a no-cost smoke test, `MockModelProvider` is deterministic and returns a
fixed development response; it is not a reasoning model and does not provide
real autonomous intelligence. It sends no prompts externally and requires no
API key. Hosted providers remain disabled unless separately configured under
the zero-budget policy.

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
`127.0.0.1`. Android may stop background processes to save battery; neither
the API nor worker is an always-on cloud service.

## Zero-budget guarantees and limits

- Default inference for development is the deterministic mock provider; it
  requires no API key and sends no prompt to a third party.
- The current account and task API uses local SQLite.
- No paid API fallback is permitted by the zero-budget model-routing policy.
- A free account or open model does not guarantee free inference, hosting,
  storage, bandwidth, or electricity.
- Local SQLite is single-instance development storage, not a multi-device sync
  database and not a backup.
- The lease-aware worker, bounded model/tool loop, encrypted conversation
  checkpoints, exact-call approval resumption, encrypted memory, and phone-first
  web control panel are implemented. A native Android app, encrypted file vault,
  isolated execution sandbox, and production hosting are not yet implemented.
- Do not expose this API to the public internet. Public deployment requires
  HTTPS, trusted-proxy-aware rate limiting, abuse monitoring, email verification,
  production persistence, backups, and a security review.


## Phone-first control panel

The local API serves a responsive control panel at the same origin as the API.
On the Android phone running Termux, start the deterministic mock worker:

```bash
bash scripts/run_local_mock_worker.sh
```

Open `http://127.0.0.1:8000` in the phone's browser. Use the first-account
setup form with the local `AETHER_BOOTSTRAP_TOKEN`, then sign in. The bootstrap
flow displays one-time recovery codes before login; copy them and store them
offline before continuing. Do not screenshot or share the codes.

The browser panel supports task submission, status/history, cancellation and
resume, exact tool approvals, external-operation reconciliation, and encrypted
memory create/read/edit/delete. Model sharing for memory is off by default.
The panel can be installed from the browser's Add to Home screen / Install app
menu.

The service worker caches only the static interface shell so the panel can
open without a network connection. It deliberately bypasses every `/v1/` API
request: task data, account information, credentials, and memory are never
cached by the service worker. The backend process must still be running for
sign-in, task execution, or data access. Offline shell availability is not
offline inference, cloud storage, or offline task execution.

The default mock provider returns a fixed test response. It verifies the
end-to-end worker lifecycle but is not a conversational AI model. The optional
OpenRouter worker is separate and only accepts explicitly public tasks.

## Optional OpenRouter free worker (public data only)

AETHER includes an optional OpenRouter worker using a pinned `:free` model.
It is not enabled by the default API or mock launcher. The free endpoint is
rate-limited and its provider terms prohibit confidential or personal data.
AETHER therefore defaults every task to `confidential`; only choose
`data_class: "public"` when the entire task and its context are genuinely
public. AETHER does not automatically detect personal information.

1. Create an OpenRouter account and an API key. Do not buy credits for this
   free-model path; an account and API key are still required.
2. Copy `.env.example` to `.env`:
   `cp .env.example .env`
3. Generate the bootstrap and checkpoint keys locally:
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`
   `python -c "from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key; print(generate_checkpoint_key())"`
4. Put those generated values, your OpenRouter API key, and the pinned
   `OPENROUTER_MODEL_ID` into the local `.env`. Keep the file local; never
   commit it or paste credentials into source code, issues, screenshots, or chat.
5. Keep `OPENROUTER_MODEL_ID` on a pinned model ID ending in `:free`.
6. Start the worker:

```bash
bash scripts/run_local_openrouter_worker.sh
```

The worker checks the key's live daily free-model quota before each inference
request and stops if that quota cannot be verified. It never falls back to a
paid model. OpenRouter also enforces its platform rate limits and may return
429 responses when a provider is busy or the free quota is exhausted.

To opt a task into this public-only route, create it with an explicit public
classification:

```json
{"title":"Summarize public documentation","data_class":"public"}
```

Do not include private conversations, personal documents, account data,
recovery codes, API keys, or any confidential information in such a task.
Use the default confidential classification for ordinary personal tasks.
The free model endpoint's provider logs request data under its published terms;
this route is not suitable for private assistant memory or sensitive work.

## Optional local model inference (no hosted API key)

AETHER's OpenAI-compatible adapter can connect to an OpenAI-compatible server
bound to loopback without an API key. One possible server is `llama.cpp`:

```bash
llama-server -m /path/to/model.gguf --host 127.0.0.1 --port 8080
```

The model file is not included in AETHER. Obtaining weights requires storage
and an initial download; running inference consumes local CPU, RAM, battery,
and electricity. On a phone, begin only with a small quantized model and
benchmark memory use, latency, and thermal behavior. A model may not support
tool calling or vision even if the server implements the API shape.

A local adapter/router can be configured in application code:

```python
from backend.app.models.contracts import ModelCapabilities
from backend.app.models.openai_compatible import OpenAICompatibleChatProvider
from backend.app.models.registry import CostClass, ModelRecord, ModelRegistry
from backend.app.models.router import ModelRouter

provider = OpenAICompatibleChatProvider(
    base_url="http://127.0.0.1:8080/v1",
)
record = ModelRecord(
    provider="openai_compatible",
    model_id="local-model",
    capabilities=ModelCapabilities(tool_calling=False, vision=False),
    cost_class=CostClass.LOCAL,
    local_execution=True,
    context_window_tokens=2048,
)
registry = ModelRegistry([record])
router = ModelRouter(
    registry,
    {("openai_compatible", "local-model"): provider},
)
```

Replace `local-model` and the context-window value with the exact server model
identifier and a verified model limit. Do not claim tool-calling or vision
capability unless that model/server combination has been tested. Remote
endpoints still require HTTPS and an API key. This snippet configures the
provider library only; the default API app still uses the deterministic mock
worker unless a separate trusted worker factory injects this router.

"""Create private, throwaway credentials for a personal AETHER Codespace."""
from __future__ import annotations

import os
import secrets
from pathlib import Path

from backend.app.persistence.sqlite_checkpoints import generate_checkpoint_key

root = Path(__file__).resolve().parents[1]
env_path = root / ".env"
data_dir = root / "data"
data_dir.mkdir(mode=0o700, exist_ok=True)
try:
    data_dir.chmod(0o700)
except OSError:
    pass

if not env_path.exists():
    bootstrap_token = secrets.token_urlsafe(36)
    checkpoint_key = generate_checkpoint_key()
    values = (
        f"AETHER_BOOTSTRAP_TOKEN={bootstrap_token}\n"
        f"AETHER_CHECKPOINT_KEY={checkpoint_key}\n"
        "AETHER_DB_PATH=data/aether.sqlite3\n"
        "AETHER_HOST=0.0.0.0\n"
        "AETHER_PORT=8000\n"
        "AETHER_CODESPACES_SETUP=1\n"
    )
    descriptor = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(values)
else:
    # Never overwrite a user's existing local configuration.
    existing = env_path.read_text(encoding="utf-8")
    if "AETHER_CODESPACES_SETUP=1" not in existing:
        with env_path.open("a", encoding="utf-8") as handle:
            handle.write("\nAETHER_CODESPACES_SETUP=1\n")

    lines = dict(
        line.split("=", 1)
        for line in env_path.read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    )
    bootstrap_token = lines.get("AETHER_BOOTSTRAP_TOKEN", "")
    if not bootstrap_token:
        raise SystemExit(".env exists but AETHER_BOOTSTRAP_TOKEN is missing; refusing to replace it.")

token_path = data_dir / "codespaces-bootstrap-token.txt"
if not token_path.exists():
    descriptor = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(bootstrap_token)

try:
    env_path.chmod(0o600)
    token_path.chmod(0o600)
except OSError:
    pass

print("AETHER Codespaces credentials prepared. The bootstrap token is available only through the private, one-time setup endpoint.")

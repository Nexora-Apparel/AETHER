"""Copy shared non-style assets into the Cloudflare PWA bundle.\n\nThe local backend and Cloudflare PWA maintain independent visual styles.

The local backend and Cloudflare Access frontends intentionally have separate
HTML and JavaScript entrypoints because they use different authentication.
"""
from __future__ import annotations

import filecmp
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "backend" / "app" / "api" / "static"
TARGET = ROOT / "cloudflare" / "public"

FILES = {
    "manifest.webmanifest": "static/manifest.webmanifest",
    "icon.svg": "static/icon.svg",
    "icon-192.png": "static/icon-192.png",
    "icon-512.png": "static/icon-512.png",
    "sw.js": "sw.js",
}


def sync(*, check: bool = False) -> bool:
    mismatches: list[str] = []
    for source_name, target_name in FILES.items():
        source = SOURCE / source_name
        target = TARGET / target_name
        if not source.is_file():
            raise FileNotFoundError(source)
        if check:
            if not target.is_file() or not filecmp.cmp(source, target, shallow=False):
                mismatches.append(target_name)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    if mismatches:
        raise SystemExit("Cloudflare asset copies are stale: " + ", ".join(mismatches))
    return True


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sync(check=args.check)

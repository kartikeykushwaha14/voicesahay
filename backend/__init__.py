"""Load keys from a local .env file (if there is one) BEFORE anything reads them.
.env is git-ignored, so keys never reach GitHub. No .env = the app still starts (demo mode, "key not set" notes)."""
import os
from pathlib import Path


def _load_env(path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:      # real environment variables win; empty values are ignored
            os.environ[key] = value


_load_env(Path(__file__).resolve().parent.parent / ".env")

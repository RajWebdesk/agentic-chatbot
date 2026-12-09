"""Creates the key that signs visitor session tokens (SESSION_SIGNING_KEY; Phase 6, D-073).

Run from the repository root (the backend runs in Docker, which reads backend/.env):

    uv run python -m scripts.make_session_key --write

`--write` appends the new key to backend/.env (an ignored file) WITHOUT printing it. It refuses to replace a key
that already exists. Without `--write` it only explains what it would do. Unlike the store-token key, losing or
changing this key loses no data: every visitor just gets a new session.
"""

import secrets
import sys
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
SETTING = "SESSION_SIGNING_KEY"


def has_key(text: str) -> bool:
    for line in text.splitlines():
        name, _, value = line.partition("=")
        if name.strip() == SETTING and value.strip():
            return True
    return False


def write_key(env_file: Path = ENV_FILE) -> bool:
    """Append a new key to the file. Returns False (and changes nothing) if one is set."""
    existing = env_file.read_text(encoding="utf-8") if env_file.exists() else ""
    if has_key(existing):
        return False
    separator = "" if not existing or existing.endswith("\n") else "\n"
    with env_file.open("a", encoding="utf-8", newline="") as handle:
        handle.write(
            f"{separator}\n# Signs visitor session tokens. Never share or commit it.\n"
            f"{SETTING}={secrets.token_urlsafe(48)}\n"
        )
    return True


def main(argv: list[str]) -> int:
    if "--write" not in argv:
        print(f"This would append a new {SETTING} to {ENV_FILE} without showing it.")
        print("Run again with --write to do it.")
        return 0
    if write_key():
        print(f"A new {SETTING} was added to {ENV_FILE} (not shown). Restart the backend to use it.")
        return 0
    print(f"{SETTING} is already set in {ENV_FILE}. Nothing was changed.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

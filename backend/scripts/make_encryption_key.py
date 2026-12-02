"""Creates the key that seals store access tokens (TOKEN_ENCRYPTION_KEY).

Run from the backend folder:

    uv run python -m scripts.make_encryption_key --write

`--write` appends the new key to backend/.env (an ignored file) WITHOUT printing it. It
refuses to replace a key that already exists, because tokens sealed with the old key could
then never be opened again. Without `--write` it only explains what it would do.
"""

import sys
from pathlib import Path

from cryptography.fernet import Fernet

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
SETTING = "TOKEN_ENCRYPTION_KEY"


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
            f"{separator}\n# Seals store access tokens in the database. Never share or commit it,\n"
            f"# and keep a private backup: without it saved tokens cannot be opened.\n"
            f"{SETTING}={Fernet.generate_key().decode('ascii')}\n"
        )
    return True


def main(argv: list[str]) -> int:
    if "--write" not in argv:
        print(f"This would append a new {SETTING} to {ENV_FILE} without showing it.")
        print("Run again with --write to do it.")
        return 0
    if write_key():
        print(f"A new {SETTING} was added to {ENV_FILE} (not shown).")
        print("Back that file up somewhere private: without the key, saved store tokens cannot be opened.")
        return 0
    print(f"{SETTING} is already set in {ENV_FILE}. Nothing was changed.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

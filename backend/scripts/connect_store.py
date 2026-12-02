"""Connects a project to its Shopify store, keeping the access token encrypted.

Run from the backend folder:

    uv run python -m scripts.connect_store --domain your-store.myshopify.com
    uv run python -m scripts.connect_store --from-env      # take both values from backend/.env
    uv run python -m scripts.connect_store --from-env --erase-from-env   # ...then delete the plain-text token line
    uv run python -m scripts.connect_store --status
    uv run python -m scripts.connect_store --disconnect

The token is typed at a HIDDEN prompt, or read from backend/.env with --from-env (it must
be in the file as SHOPIFY_STOREFRONT_ACCESS_TOKEN). It is never a command-line argument
(those are saved in shell history and visible to other programs) and it is never printed. Until the merchant
"Install app" flow exists (Phase 7) this is how the development store is connected.
Only a development store should be connected while the Gemini key is a free-tier key.
"""

import argparse
import getpass
import re
import sys
import uuid
from pathlib import Path

from dotenv import dotenv_values

from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID
from app.security.crypto import SecretsError, TokenCipher, get_token_cipher
from app.stores.connections import (
    StoreConnectionError,
    disable_store_connection,
    load_store_credentials,
    save_store_connection,
)


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
ENV_DOMAIN = "SHOPIFY_STORE_DOMAIN"
ENV_TOKEN = "SHOPIFY_STOREFRONT_ACCESS_TOKEN"


def clean_domain_input(text: str) -> str:
    """Accept what people naturally paste ('https://my-shop.myshopify.com/') and reduce it to the
    bare address. Anything odd is left in place, so the strict address check still refuses it."""
    cleaned = text.strip()
    cleaned = re.sub(r"^https?://", "", cleaned, flags=re.IGNORECASE)
    return cleaned.rstrip("/")


def read_from_env_file(env_file: Path = ENV_FILE) -> tuple[str, str]:
    """(domain, token) from the .env file. Raises StoreConnectionError if either is missing."""
    values = dotenv_values(env_file) if env_file.exists() else {}
    domain, token = (values.get(ENV_DOMAIN) or "").strip(), (values.get(ENV_TOKEN) or "").strip()
    if not domain or not token:
        raise StoreConnectionError(f"{ENV_DOMAIN} and {ENV_TOKEN} must both be set in {env_file}.")
    return clean_domain_input(domain), token


def erase_token_from_env_file(env_file: Path = ENV_FILE) -> bool:
    """Delete the SHOPIFY_STOREFRONT_ACCESS_TOKEN line (and nothing else) from the file.
    Returns whether a line was removed. Used only after the token was saved encrypted."""
    if not env_file.exists():
        return False
    raw = env_file.read_bytes().decode("utf-8")  # bytes, so Windows line endings are kept as they are
    newline = "\r\n" if "\r\n" in raw else "\n"
    lines = raw.split(newline)
    kept = [line for line in lines if line.partition("=")[0].strip() != ENV_TOKEN]
    if len(kept) == len(lines):
        return False
    with env_file.open("w", encoding="utf-8", newline="") as handle:
        handle.write(newline.join(kept))
    return True


def connect(db: Session, cipher: TokenCipher, *, project_id: uuid.UUID, domain: str, token: str) -> str:
    save_store_connection(
        db, cipher, project_id=project_id, platform="shopify",
        shop_domain=domain, token_kind="storefront_private", token=token,
    )
    db.commit()
    return f"Connected project {project_id} to {domain.strip().lower()} (token stored encrypted)."


def status(db: Session, cipher: TokenCipher, *, project_id: uuid.UUID) -> str:
    credentials = load_store_credentials(db, cipher, project_id=project_id)
    if credentials is None:
        return f"Project {project_id} has no active store connection."
    return (
        f"Project {project_id} is connected to {credentials.shop_domain} "
        f"({credentials.platform}, {credentials.token_kind}); the token opens correctly "
        f"({len(credentials.token)} characters, not shown)."
    )


def disconnect(db: Session, *, project_id: uuid.UUID) -> str:
    changed = disable_store_connection(db, project_id=project_id)
    db.commit()
    return "Store connection disabled." if changed else "There was no store connection to disable."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Connect a project to its Shopify store.")
    parser.add_argument("--domain", help="shop address, for example your-store.myshopify.com")
    parser.add_argument("--project-id", type=uuid.UUID, default=DEFAULT_PROJECT_ID, help="defaults to the Default project")
    parser.add_argument("--from-env", action="store_true", help=f"read {ENV_DOMAIN} and {ENV_TOKEN} from backend/.env")
    parser.add_argument("--erase-from-env", action="store_true",
                        help=f"with --from-env: after saving, delete the plain-text {ENV_TOKEN} line from backend/.env")
    parser.add_argument("--status", action="store_true", help="show whether the project is connected")
    parser.add_argument("--disconnect", action="store_true", help="switch the connection off")
    args = parser.parse_args(argv)

    if not (args.domain or args.from_env or args.status or args.disconnect):
        parser.print_help()
        return 2
    try:
        cipher = get_token_cipher()
    except SecretsError as error:
        print(f"Cannot start: {error}")
        return 2

    try:
        with SessionLocal() as db:
            if args.status:
                print(status(db, cipher, project_id=args.project_id))
            elif args.disconnect:
                print(disconnect(db, project_id=args.project_id))
            elif args.from_env:
                domain, token = read_from_env_file()
                print(connect(db, cipher, project_id=args.project_id, domain=domain, token=token))
                if args.erase_from_env:
                    # Only reached if saving succeeded (an error above skips this).
                    erased = erase_token_from_env_file()
                    print("The plain-text token line was removed from backend/.env." if erased else "No plain-text token line was found to remove.")
            else:
                token = getpass.getpass("Paste the private storefront token (input is hidden): ").strip()
                print(connect(db, cipher, project_id=args.project_id, domain=clean_domain_input(args.domain), token=token))
    except (StoreConnectionError, SecretsError) as error:
        print(f"Not done: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

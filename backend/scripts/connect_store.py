"""Connects a project to its store (Shopify, BigCommerce or Magento), keeping the access token encrypted.

Run from the backend folder:

    uv run python -m scripts.connect_store --domain your-store.myshopify.com
    uv run python -m scripts.connect_store --platform bigcommerce --domain <store hash>
    uv run python -m scripts.connect_store --platform magento --domain shop.example.com
    uv run python -m scripts.connect_store --from-env      # take both values from backend/.env
    uv run python -m scripts.connect_store --from-env --erase-from-env   # ...then delete the plain-text token line
    uv run python -m scripts.connect_store --status
    uv run python -m scripts.connect_store --disconnect
    uv run python -m scripts.connect_store --admin-token      # turn on order lookup (hidden prompt; read_orders only)
    uv run python -m scripts.connect_store --remove-admin-token

--domain is the Shopify address, the BigCommerce store hash (the part after /stores/ in the API path), or the Magento
store's public host name (no https://, path, port or IP address). The Admin-token and .env options are Shopify only.

The token is typed at a HIDDEN prompt, or (Shopify only) read from backend/.env with --from-env (it must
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

from app import rls
from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID
from app.security.crypto import SecretsError, TokenCipher, get_token_cipher
from app.stores.connections import (
    StoreConnectionError,
    disable_store_connection,
    load_admin_credentials,
    load_store_credentials,
    remove_admin_token,
    save_admin_token,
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


PLATFORMS = {
    # platform: (token kind stored, what the hidden prompt asks for)
    "shopify": ("storefront_private", "Paste the private storefront token (input is hidden): "),
    "bigcommerce": ("api_account", "Paste the BigCommerce API account access token (input is hidden): "),
    "magento": ("integration_token", "Paste the Magento integration access token (input is hidden): "),
}


def clean_store_input(platform: str, text: str) -> str:
    """Shopify and Magento: reduce a pasted URL to the bare address. BigCommerce: the store hash is only trimmed."""
    return text.strip() if platform == "bigcommerce" else clean_domain_input(text)


def connect(db: Session, cipher: TokenCipher, *, project_id: uuid.UUID, domain: str, token: str, platform: str = "shopify") -> str:
    save_store_connection(
        db, cipher, project_id=project_id, platform=platform,
        shop_domain=domain, token_kind=PLATFORMS[platform][0], token=token,
    )
    db.commit()
    return f"Connected project {project_id} to {domain.strip().lower()} ({platform}; token stored encrypted)."


def status(db: Session, cipher: TokenCipher, *, project_id: uuid.UUID) -> str:
    credentials = load_store_credentials(db, cipher, project_id=project_id)
    if credentials is None:
        return f"Project {project_id} has no active store connection."
    return (
        f"Project {project_id} is connected to {credentials.shop_domain} "
        f"({credentials.platform}, {credentials.token_kind}); the token opens correctly "
        f"({len(credentials.token)} characters, not shown)."
    )


def credentials_platform(db: Session, cipher: TokenCipher, project_id: uuid.UUID) -> str | None:
    credentials = load_store_credentials(db, cipher, project_id=project_id)
    return credentials.platform if credentials else None


def disconnect(db: Session, *, project_id: uuid.UUID) -> str:
    changed = disable_store_connection(db, project_id=project_id)
    db.commit()
    return "Store connection disabled." if changed else "There was no store connection to disable."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Connect a project to its store.")
    parser.add_argument("--platform", choices=sorted(PLATFORMS), default="shopify", help="defaults to shopify")
    parser.add_argument("--domain", help="Shopify: your-store.myshopify.com. BigCommerce: the store hash. Magento: the public host name")
    parser.add_argument("--project-id", type=uuid.UUID, default=DEFAULT_PROJECT_ID, help="defaults to the Default project")
    parser.add_argument("--from-env", action="store_true", help=f"read {ENV_DOMAIN} and {ENV_TOKEN} from backend/.env")
    parser.add_argument("--erase-from-env", action="store_true",
                        help=f"with --from-env: after saving, delete the plain-text {ENV_TOKEN} line from backend/.env")
    parser.add_argument("--status", action="store_true", help="show whether the project is connected")
    parser.add_argument("--admin-token", action="store_true",
                        help="save the Shopify Admin token (read_orders scope only) at a hidden prompt; this switches order lookup on (D-085)")
    parser.add_argument("--remove-admin-token", action="store_true", help="delete the Admin token; this switches order lookup off")
    parser.add_argument("--disconnect", action="store_true", help="switch the connection off")
    args = parser.parse_args(argv)

    if not (args.domain or args.from_env or args.status or args.disconnect or args.admin_token or args.remove_admin_token):
        parser.print_help()
        return 2
    if args.platform != "shopify" and (args.from_env or args.admin_token or args.remove_admin_token):
        print("Not done: --from-env, --admin-token and --remove-admin-token are for Shopify only (one token covers orders on this platform).")
        return 2
    try:
        cipher = get_token_cipher()
    except SecretsError as error:
        print(f"Cannot start: {error}")
        return 2

    try:
        with SessionLocal() as db:
            rls.use(db, project_id=args.project_id)
            if args.admin_token:
                token = getpass.getpass("Paste the Admin API token, read_orders scope ONLY (input is hidden): ").strip()
                save_admin_token(db, cipher, project_id=args.project_id, token=token)
                db.commit()
                print("Admin token stored encrypted. Order lookup is now ON for this project.")
            elif args.remove_admin_token:
                removed = remove_admin_token(db, project_id=args.project_id)
                db.commit()
                print("Admin token deleted. Order lookup is OFF." if removed else "There was no Admin token.")
            elif args.status:
                print(status(db, cipher, project_id=args.project_id))
                admin = load_admin_credentials(db, cipher, project_id=args.project_id)
                if admin or credentials_platform(db, cipher, args.project_id) in ("bigcommerce", "magento"):
                    print("Order lookup: ON (admin token present)." if admin else "Order lookup: ON (this platform's one token covers orders).")
                else:
                    print("Order lookup: OFF (no admin token).")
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
                token = getpass.getpass(PLATFORMS[args.platform][1]).strip()
                print(connect(db, cipher, project_id=args.project_id, domain=clean_store_input(args.platform, args.domain), token=token, platform=args.platform))
    except (StoreConnectionError, SecretsError) as error:
        print(f"Not done: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

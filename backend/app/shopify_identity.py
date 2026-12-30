"""Recognising a shopper who is signed in to a Shopify store (D-106). For the store owner's dashboard only.

How a claim is trusted:

  1. The widget, on the store's own website, asks `/apps/askbott/identity`. Shopify forwards that to this backend (an "app
     proxy"), adds `logged_in_customer_id`, and signs the address with the store app's CLIENT SECRET. A visitor cannot make
     that signature, and never sees it.
  2. The backend checks the signature and answers with a short-lived PROOF signed with its own key.
  3. The widget sends the proof with its session token (`POST /api/identity`), and the session is linked to the customer.

The customer's number, name and email are shown to the project's members. They are never given to the AI, never logged, and
they unlock nothing: an order still needs its number with the matching email or phone.
"""

import hashlib
import hmac
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.commerce.shopify.client import ShopifyAdminClient
from app.models import SessionCustomer, ShopifyIdentity, StoreConnection
from app.security.crypto import SecretsError, TokenCipher
from app.sessions import keyed_digest
from app.stores.connections import StoreConnectionError, StoreCredentials, check_token

logger = logging.getLogger(__name__)

SIGNED_ADDRESS_MAX_AGE = 300  # seconds: how old Shopify's signed address may be
PROOF_SECONDS = 120  # how long the browser has to hand the proof back
SECRET_LABEL = "shopify-app-secret"  # sealed under its own label, so it cannot be opened as a store token (or the reverse)
SEEN_EVERY = timedelta(hours=1)
_CUSTOMER_ID = re.compile(r"[0-9]{1,20}")

CUSTOMER_QUERY = """
query SignedInCustomer($id: ID!) {
  customer(id: $id) { displayName defaultEmailAddress { emailAddress } }
}
"""


def is_customer_id(value: str) -> bool:
    return bool(_CUSTOMER_ID.fullmatch(value))


# ---------------------------------------------------------------- what Shopify signed


def signature_is_right(params: list[tuple[str, str]], secret: str) -> bool:
    """Shopify's app proxy rule: every other parameter as `key=value`, sorted, joined with nothing, HMAC-SHA256 in hex.

    A repeated key is refused outright. Shopify would sign the values joined together, so a visitor who added their own
    `logged_in_customer_id` to the address must never get to choose which of the two is read.
    """
    values = dict(params)
    if len(values) != len(params):
        return False
    given = values.pop("signature", "")
    message = "".join(sorted(f"{key}={value}" for key, value in values.items()))
    expected = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode("ascii"), given.encode("utf-8"))


def is_recent(timestamp: str) -> bool:
    return timestamp.isascii() and timestamp.isdigit() and len(timestamp) <= 12 and abs(time.time() - int(timestamp)) <= SIGNED_ADDRESS_MAX_AGE


# ---------------------------------------------------------------- our own proof, carried by the browser


def make_proof(project_id: uuid.UUID, customer_id: str, *, now: float | None = None) -> str:
    body = f"{project_id.hex}.{customer_id}.{int(now if now is not None else time.time()) + PROOF_SECONDS}"
    return f"{body}.{keyed_digest('shopify-proof', body)}"


def read_proof(proof: str) -> tuple[uuid.UUID, str] | None:
    """(project id, customer id) from a proof this backend made and that has not run out; otherwise None."""
    body, _, signature = proof.rpartition(".")
    if not body or not hmac.compare_digest(keyed_digest("shopify-proof", body).encode("ascii"), signature.encode("utf-8")):
        return None
    project, customer_id, expires = body.split(".")
    return (uuid.UUID(hex=project), customer_id) if time.time() <= int(expires) else None


def visitor_tag(project_id: uuid.UUID, customer_id: str) -> str:
    """Lets the widget notice that a DIFFERENT person is signed in now, without keeping the customer's number in the browser."""
    return keyed_digest("shopify-who", f"{project_id.hex}.{customer_id}")[:24]


# ---------------------------------------------------------------- the app's client secret


def check_secret(secret: str) -> str:
    secret = check_token(secret.strip())
    if secret.startswith("shpat_"):
        raise StoreConnectionError("That is an Admin access token. Paste the app's client secret instead.")
    if len(secret) < 16:
        raise StoreConnectionError("That is too short to be an app client secret.")
    return secret


def _shopify_connection(db: Session, project_id: uuid.UUID) -> StoreConnection | None:
    return db.scalar(
        select(StoreConnection).where(
            StoreConnection.project_id == project_id, StoreConnection.status == "active", StoreConnection.platform == "shopify"
        )
    )


def load_secret(db: Session, cipher: TokenCipher, project_id: uuid.UUID) -> tuple[str, str] | None:
    """(client secret, shop domain) when this project has an active Shopify store AND a secret saved for that store."""
    connection = _shopify_connection(db, project_id)
    row = db.get(ShopifyIdentity, project_id)
    if connection is None or row is None:
        return None
    try:  # sealed to the shop's address: a secret left over from another shop cannot be opened
        secret = cipher.decrypt(row.encrypted_secret, project_id=project_id, platform=SECRET_LABEL, shop_domain=connection.shop_domain)
    except SecretsError:
        logger.warning("the saved app secret could not be opened (project=%s)", project_id)
        return None
    return secret, connection.shop_domain


def save_secret(db: Session, cipher: TokenCipher, *, project_id: uuid.UUID, secret: str) -> None:
    secret = check_secret(secret)
    connection = _shopify_connection(db, project_id)
    if connection is None:
        raise StoreConnectionError("Connect a Shopify store first.")
    row = db.get(ShopifyIdentity, project_id) or ShopifyIdentity(project_id=project_id)
    row.encrypted_secret = cipher.encrypt(secret, project_id=project_id, platform=SECRET_LABEL, shop_domain=connection.shop_domain)
    row.key_version = cipher.key_version
    row.updated_at = datetime.now(timezone.utc)
    row.last_seen_at = None  # not confirmed until Shopify sends an address signed with THIS secret
    db.add(row)
    db.flush()
    logger.info("app secret saved (project=%s)", project_id)


def remove_secret(db: Session, project_id: uuid.UUID) -> bool:
    removed = db.execute(delete(ShopifyIdentity).where(ShopifyIdentity.project_id == project_id)).rowcount
    return bool(removed)


def note_confirmed(db: Session, project_id: uuid.UUID) -> bool:
    """Remember that a correctly signed address arrived (the dashboard shows it). True if something changed."""
    row = db.get(ShopifyIdentity, project_id)
    now = datetime.now(timezone.utc)
    if row is None or (row.last_seen_at and now - row.last_seen_at < SEEN_EVERY):
        return False
    row.last_seen_at = now
    return True


# ---------------------------------------------------------------- the link and the customer's details


def fetch_details(credentials: StoreCredentials, customer_id: str) -> tuple[str | None, str | None]:
    """(name, email) from Shopify, or Nones: the token may lack permission to read customers, or the store may not answer.
    The customer is then shown by number only."""
    try:
        data = ShopifyAdminClient(credentials).query(CUSTOMER_QUERY, {"id": f"gid://shopify/Customer/{customer_id}"})
        customer = data.get("customer") or {}
        name = customer.get("displayName")
        email = (customer.get("defaultEmailAddress") or {}).get("emailAddress")
    except Exception as error:  # noqa: BLE001  (identification must work without the details)
        logger.info("customer details not available (%s)", type(error).__name__)
        return None, None
    return (str(name)[:200] if name else None), (str(email)[:320] if email else None)


def linked_customer(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> SessionCustomer | None:
    return db.scalar(select(SessionCustomer).where(SessionCustomer.session_id == session_id, SessionCustomer.project_id == project_id))

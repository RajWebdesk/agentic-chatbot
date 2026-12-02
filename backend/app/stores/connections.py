"""Saving and loading a project's store connection (with the token encrypted).

Rules this module keeps:
  * the plain token exists only briefly in memory: it is sealed before it is saved, and
    opened only when a caller asks for the credentials;
  * the project always comes from the caller (the backend's trusted project resolution),
    and every query filters by it, so one project can never load another's credentials;
  * credentials never appear in logs, reprs or error messages.
"""

import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import SHOPIFY_DOMAIN_PATTERN, StoreConnection
from app.security.crypto import TokenCipher

logger = logging.getLogger(__name__)

_SHOPIFY_DOMAIN = re.compile(SHOPIFY_DOMAIN_PATTERN)
_MAX_TOKEN_CHARS = 512
SUPPORTED_PLATFORMS = ("shopify",)


class StoreConnectionError(Exception):
    """A store connection could not be saved. Messages are safe to show."""


class StoreAlreadyConnectedError(StoreConnectionError):
    """That shop is already connected to a different project."""


@dataclass(frozen=True)
class StoreCredentials:
    """What an adapter needs to call a store. `token` is hidden from repr and logs."""

    project_id: uuid.UUID
    platform: str
    shop_domain: str
    token_kind: str
    token: str = field(repr=False)


def normalise_shop_domain(platform: str, shop_domain: str) -> str:
    """Trim and lower-case an address, then insist it is exactly `<name>.myshopify.com`.

    The address is later put into request URLs, so anything else (a custom domain, a path, a
    port, an `@`, a look-alike such as `x.myshopify.com.evil.com`) is refused.
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise StoreConnectionError(f"Unsupported platform: {platform!r}")
    cleaned = shop_domain.strip().lower()
    if not _SHOPIFY_DOMAIN.fullmatch(cleaned) or len(cleaned) > 255:
        raise StoreConnectionError(
            "The shop address must look like your-store.myshopify.com (no https://, no path, no custom domain)."
        )
    return cleaned


def check_token(token: str) -> str:
    """Refuse an obviously mis-pasted token (empty, spaces, line breaks, very long)."""
    if not token or len(token) > _MAX_TOKEN_CHARS:
        raise StoreConnectionError("The access token is empty or too long.")
    if not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
        raise StoreConnectionError("The access token contains spaces or unusual characters. Paste it again.")
    return token


def save_store_connection(
    db: Session,
    cipher: TokenCipher,
    *,
    project_id: uuid.UUID,
    platform: str,
    shop_domain: str,
    token_kind: str,
    token: str,
) -> uuid.UUID:
    """Connect (or reconnect) a project's store. Returns the connection id, never the token."""
    domain = normalise_shop_domain(platform, shop_domain)
    token = check_token(token)
    sealed = cipher.encrypt(token, project_id=project_id, platform=platform, shop_domain=domain)

    connection = db.scalar(select(StoreConnection).where(StoreConnection.project_id == project_id))
    try:
        if connection is None:
            connection = StoreConnection(
                project_id=project_id,
                platform=platform,
                shop_domain=domain,
                token_kind=token_kind,
                encrypted_token=sealed,
                key_version=cipher.key_version,
            )
            db.add(connection)
        else:
            connection.platform = platform
            connection.shop_domain = domain
            connection.token_kind = token_kind
            connection.encrypted_token = sealed
            connection.key_version = cipher.key_version
            connection.status = "active"
            connection.updated_at = func.now()
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        # Most likely the shop is already connected to another project (a unique rule).
        raise StoreAlreadyConnectedError("That shop is already connected to another project.") from exc
    logger.info("store connection saved (project=%s, platform=%s, shop=%s)", project_id, platform, domain)
    return connection.id


def load_store_credentials(
    db: Session, cipher: TokenCipher, *, project_id: uuid.UUID
) -> StoreCredentials | None:
    """This project's credentials, or None if it has no ACTIVE store connection.

    Raises SecretsError if the stored token cannot be opened for exactly this project and shop.
    """
    connection = db.scalar(
        select(StoreConnection).where(
            StoreConnection.project_id == project_id, StoreConnection.status == "active"
        )
    )
    if connection is None:
        return None
    # Re-check the address on the way out too: it is about to be used in a URL.
    domain = normalise_shop_domain(connection.platform, connection.shop_domain)
    token = cipher.decrypt(
        connection.encrypted_token,
        project_id=project_id,
        platform=connection.platform,
        shop_domain=domain,
    )
    return StoreCredentials(
        project_id=project_id,
        platform=connection.platform,
        shop_domain=domain,
        token_kind=connection.token_kind,
        token=token,
    )


def project_has_connected_store(
    project_id: uuid.UUID, session_factory: Callable[[], Session] | None = None
) -> bool:
    """True if this project has an ACTIVE store connection (the token is not opened)."""
    from app.db import SessionLocal  # imported here to keep this module free of a hard database dependency

    with (session_factory or SessionLocal)() as db:
        found = db.scalar(
            select(StoreConnection.id).where(
                StoreConnection.project_id == project_id, StoreConnection.status == "active"
            )
        )
    return found is not None


def disable_store_connection(db: Session, *, project_id: uuid.UUID) -> bool:
    """Switch a project's store off without deleting it. Returns whether one existed."""
    connection = db.scalar(select(StoreConnection).where(StoreConnection.project_id == project_id))
    if connection is None:
        return False
    connection.status = "disabled"
    connection.updated_at = func.now()
    db.flush()
    logger.info("store connection disabled (project=%s)", project_id)
    return True

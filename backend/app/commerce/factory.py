"""Finds the store adapter for a project.

Order of preference:
  1. The project's own connected store (a row in `store_connections`, token decrypted here).
  2. In DEVELOPMENT ONLY, and only for projects that have one, a fake catalogue. In any other
     environment a project with no store gets StoreNotConnectedError: it must never be shown
     made-up products, and it must never receive another project's catalogue.

`project_id` must come from the backend's trusted project resolution, never from the AI or
from tool arguments.
"""

import logging
import uuid
from collections.abc import Callable, Sequence

import httpx2
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import rls
from app.commerce.adapter import (
    Capability,
    CommerceAdapter,
    CommerceError,
    StoreNotConnectedError,
    StoreUnavailableError,
    supports,
)
from app.commerce.mock_data import DEFAULT_CATALOGUE, RawProduct
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.bigcommerce.adapter import BigCommerceAdapter
from app.commerce.bigcommerce.client import BigCommerceClient
from app.commerce.magento.adapter import MagentoAdapter
from app.commerce.magento.client import MagentoClient
from app.commerce.shopify.adapter import ShopifyCommerceAdapter, ShopifyOrdersAdapter
from app.commerce.shopify.client import ShopifyAdminClient, ShopifyStorefrontClient
from app.config import settings
from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID, StoreConnection
from app.security.crypto import SecretsError, TokenCipher, get_token_cipher
from app.stores.connections import StoreConnectionError, load_admin_credentials, load_store_credentials

logger = logging.getLogger(__name__)

# Fake catalogues, one per project. Used only in development (see above).
MOCK_CATALOGUES: dict[uuid.UUID, Sequence[RawProduct]] = {
    DEFAULT_PROJECT_ID: DEFAULT_CATALOGUE,
}


def get_commerce_adapter(
    project_id: uuid.UUID,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    cipher_factory: Callable[[], TokenCipher] = get_token_cipher,
    http_client: httpx2.Client | None = None,
) -> CommerceAdapter:
    """Return the store adapter for THIS project only."""
    if settings.commerce_use_real_store:
        adapter = _connected_store(project_id, session_factory, cipher_factory, http_client)
        if adapter is not None:
            return adapter

    if settings.environment == "development" and project_id in MOCK_CATALOGUES:
        logger.info("using the FAKE store for project %s (development only)", project_id)
        return MockCommerceAdapter(MOCK_CATALOGUES[project_id])
    raise StoreNotConnectedError("This project has no store connected.")


def project_store_has_carts(project_id: uuid.UUID) -> bool:
    """Can this project's store hold carts? Decides whether the cart tools are offered to the AI at all. Any trouble
    finding the store means no (the other tools report that problem themselves)."""
    try:
        return supports(get_commerce_adapter(project_id), Capability.CART_WRITE)
    except CommerceError:
        return False


def project_store_is_shopify(project_id: uuid.UUID) -> bool:
    """Is this project's store a Shopify store? Only then may the chat use the shopper's own cart from the browser."""
    from app.commerce.shopify.adapter import ShopifyCommerceAdapter

    try:
        return isinstance(get_commerce_adapter(project_id), ShopifyCommerceAdapter)
    except CommerceError:
        return False


def _connected_store(project_id, session_factory, cipher_factory, http_client) -> CommerceAdapter | None:
    with session_factory() as db:
        rls.use(db, project_id=project_id)
        has_connection = db.scalar(
            select(StoreConnection.id).where(
                StoreConnection.project_id == project_id, StoreConnection.status == "active"
            )
        )
        if has_connection is None:
            return None
        # A connection exists, so a problem opening it is an error, never a reason to quietly
        # fall back to fake data.
        try:
            cipher = cipher_factory()
            credentials = load_store_credentials(db, cipher, project_id=project_id)
            admin_credentials = load_admin_credentials(db, cipher, project_id=project_id)  # None except for Shopify
        except (SecretsError, StoreConnectionError) as error:
            logger.error("The stored store connection could not be opened (project=%s): %s", project_id, error)
            raise StoreUnavailableError("The store connection could not be opened.") from error
    if credentials is None:
        return None
    if credentials.platform == "bigcommerce":
        return BigCommerceAdapter(BigCommerceClient(credentials, http_client=http_client), expose_quantities=settings.expose_exact_stock)
    if credentials.platform == "magento":
        return MagentoAdapter(MagentoClient(credentials, http_client=http_client), expose_quantities=settings.expose_exact_stock)
    client = ShopifyStorefrontClient(credentials, http_client=http_client)
    if admin_credentials is not None:  # this project also allows reading orders (Phase 9, D-085)
        admin = ShopifyAdminClient(admin_credentials, http_client=http_client)
        return ShopifyOrdersAdapter(client, admin, expose_quantities=settings.expose_exact_stock)
    return ShopifyCommerceAdapter(client, expose_quantities=settings.expose_exact_stock)

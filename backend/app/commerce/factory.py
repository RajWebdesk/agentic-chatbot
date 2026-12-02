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

from app.commerce.adapter import CommerceAdapter, StoreNotConnectedError, StoreUnavailableError
from app.commerce.mock_data import DEFAULT_CATALOGUE, RawProduct
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.config import settings
from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID, StoreConnection
from app.security.crypto import SecretsError, TokenCipher, get_token_cipher
from app.stores.connections import StoreConnectionError, load_store_credentials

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


def _connected_store(project_id, session_factory, cipher_factory, http_client) -> CommerceAdapter | None:
    with session_factory() as db:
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
            credentials = load_store_credentials(db, cipher_factory(), project_id=project_id)
        except (SecretsError, StoreConnectionError) as error:
            logger.error("The stored store connection could not be opened (project=%s): %s", project_id, error)
            raise StoreUnavailableError("The store connection could not be opened.") from error
    if credentials is None:
        return None
    client = ShopifyStorefrontClient(credentials, http_client=http_client)
    return ShopifyCommerceAdapter(client, expose_quantities=settings.expose_exact_stock)

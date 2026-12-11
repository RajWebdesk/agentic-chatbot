"""Checking a store address and private storefront token BEFORE they are saved (Phase 7, task 7.14).

One read-only question ("what is this shop called?") is sent to the store. If Shopify refuses it, nothing is saved and the
person is told, in fixed words, to check the address and token. Shopify's own error text is never passed on: it can echo what
was sent. The token is never logged or returned.
"""

import logging
import uuid

from app.commerce.adapter import CommerceError
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.stores.connections import StoreConnectionError, StoreCredentials, normalise_shop_domain

logger = logging.getLogger(__name__)

CANNOT_CONNECT = (
    "Could not connect to that store. Check the address and that you pasted the PRIVATE token of the Headless channel, "
    "then try again."
)


def verify_shopify_store(project_id: uuid.UUID, shop_domain: str, token: str) -> str:
    """The shop's name if the address and token work. Raises StoreConnectionError (safe message) otherwise."""
    domain = normalise_shop_domain("shopify", shop_domain)
    credentials = StoreCredentials(
        project_id=project_id, platform="shopify", shop_domain=domain, token_kind="storefront_private", token=token
    )
    try:
        shop = ShopifyStorefrontClient(credentials).query("query { shop { name } }")["shop"]
    except (CommerceError, KeyError, TypeError) as error:
        logger.info("store check failed (project=%s, shop=%s): %s", project_id, domain, type(error).__name__)
        raise StoreConnectionError(CANNOT_CONNECT) from None
    return str(shop.get("name") or domain)

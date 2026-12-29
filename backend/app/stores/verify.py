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
        name = ShopifyStorefrontClient(credentials).query("query { shop { name } }")["shop"].get("name")
    except (CommerceError, KeyError, TypeError, AttributeError) as error:
        logger.info("store check failed (project=%s, shop=%s): %s", project_id, domain, type(error).__name__)
        raise StoreConnectionError(CANNOT_CONNECT) from None
    return str(name or domain)


CANNOT_CONNECT_BIGCOMMERCE = (
    "Could not connect to that store. Check the store hash (the part after /stores/ in the API path) and that you pasted the "
    "API account's access token, then try again."
)


def verify_bigcommerce_store(project_id: uuid.UUID, store_hash: str, token: str) -> str:
    """The store's name if the hash and token work (one read-only question: the store's information)."""
    from app.commerce.bigcommerce.client import BigCommerceClient

    value = normalise_shop_domain("bigcommerce", store_hash)
    credentials = StoreCredentials(project_id=project_id, platform="bigcommerce", shop_domain=value, token_kind="api_account", token=token)
    try:
        status, data = BigCommerceClient(credentials).get("v2/store")
        if status != 200 or not isinstance(data, dict):
            raise StoreConnectionError(CANNOT_CONNECT_BIGCOMMERCE)
    except (CommerceError, StoreConnectionError) as error:
        logger.info("store check failed (project=%s, store=%s): %s", project_id, value, type(error).__name__)
        raise StoreConnectionError(CANNOT_CONNECT_BIGCOMMERCE) from None
    return str(data.get("name") or value)


CANNOT_CONNECT_MAGENTO = (
    "Could not connect to that store. Check the store's host name (for example shop.example.com, reachable over https from the "
    "internet) and that you pasted the integration's access token, then try again."
)


def verify_magento_store(project_id: uuid.UUID, host: str, token: str) -> str:
    """The store's host name if the address and token work (one read-only question: the store's configuration). The address
    rules (public host name only, resolved and checked before the call) are in app/commerce/magento/network.py."""
    from app.commerce.magento.client import MagentoClient

    value = normalise_shop_domain("magento", host)
    credentials = StoreCredentials(project_id=project_id, platform="magento", shop_domain=value, token_kind="integration_token", token=token)
    try:
        status, data = MagentoClient(credentials).get("store/storeConfigs")
        if status != 200 or not isinstance(data, list) or not data:
            raise StoreConnectionError(CANNOT_CONNECT_MAGENTO)
    except (CommerceError, StoreConnectionError) as error:
        logger.info("store check failed (project=%s, store=%s): %s", project_id, value, type(error).__name__)
        raise StoreConnectionError(CANNOT_CONNECT_MAGENTO) from None
    return value

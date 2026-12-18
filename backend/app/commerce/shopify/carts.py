"""Shopify carts through the Storefront API (Phase 9, task 9.8; D-085): the queries and the mapping to our `Cart`.

Field names follow the Storefront API `Cart` object; they are marked here to be verified against a real store (the
checkout scopes of the private token decide whether carts work at all).
"""

import logging
import re
from typing import Any

from app.commerce.adapter import StoreUnavailableError
from app.commerce.models import Cart, CartLine
from app.commerce.shopify.mapping import _money, clean_text

logger = logging.getLogger(__name__)

VARIANT_GID = re.compile(r"gid://shopify/ProductVariant/\d{1,20}")
# Cart and line ids are gids that may carry a ?key= part, so the pattern is deliberately loose but bounded.
CART_GID = re.compile(r"gid://shopify/Cart/[A-Za-z0-9_\-]{1,100}(\?key=[A-Za-z0-9_\-]{1,100})?")

CART_FIELDS = """
  id
  checkoutUrl
  cost { subtotalAmount { currencyCode } }
  lines(first: 50) {
    nodes {
      id
      quantity
      cost { amountPerQuantity { amount currencyCode } }
      merchandise { ... on ProductVariant { id title product { title } } }
    }
  }
"""

GET_CART = "query GetCart($id: ID!) { cart(id: $id) {" + CART_FIELDS + "} }"
CREATE_CART = (
    "mutation CartCreate($lines: [CartLineInput!]) { cartCreate(input: {lines: $lines}) { cart {" + CART_FIELDS + "} "
    "userErrors { message } } }"
)
ADD_LINES = (
    "mutation CartAdd($id: ID!, $lines: [CartLineInput!]!) { cartLinesAdd(cartId: $id, lines: $lines) { cart {"
    + CART_FIELDS + "} userErrors { message } } }"
)
UPDATE_LINES = (
    "mutation CartUpdate($id: ID!, $lines: [CartLineUpdateInput!]!) { cartLinesUpdate(cartId: $id, lines: $lines) { cart {"
    + CART_FIELDS + "} userErrors { message } } }"
)
REMOVE_LINES = (
    "mutation CartRemove($id: ID!, $ids: [ID!]!) { cartLinesRemove(cartId: $id, lineIds: $ids) { cart {"
    + CART_FIELDS + "} userErrors { message } } }"
)
VARIANTS_AVAILABLE = "query Variants($ids: [ID!]!) { nodes(ids: $ids) { ... on ProductVariant { id availableForSale } } }"


def map_cart(node: Any) -> Cart:
    """The store's cart as our model. A cart or line that cannot be read is an error, never a silently shorter cart."""
    if not isinstance(node, dict) or not isinstance(node.get("id"), str):
        raise StoreUnavailableError("The store returned an unreadable cart.")
    lines: list[CartLine] = []
    currency: str | None = None
    for line in (node.get("lines") or {}).get("nodes") or []:
        price = _money(((line or {}).get("cost") or {}).get("amountPerQuantity"))
        merchandise = (line or {}).get("merchandise") or {}
        title = clean_text((merchandise.get("product") or {}).get("title"), 200)
        quantity = line.get("quantity") if isinstance(line, dict) else None
        if price is None or not title or not isinstance(line.get("id"), str) or not isinstance(merchandise.get("id"), str) \
                or not isinstance(quantity, int) or quantity < 1:
            logger.error("A Shopify cart line could not be read")
            raise StoreUnavailableError("The store returned an unreadable cart.")
        variant_title = clean_text(merchandise.get("title"), 200)
        currency = currency or price[1]
        lines.append(
            CartLine(
                line_id=line["id"], variant_id=merchandise["id"], product_title=title,
                variant_title=None if not variant_title or variant_title == "Default Title" else variant_title,
                quantity=quantity, unit_price_minor=price[0],
            )
        )
    subtotal_currency = ((node.get("cost") or {}).get("subtotalAmount") or {}).get("currencyCode")
    currency = currency or (subtotal_currency if isinstance(subtotal_currency, str) and re.fullmatch(r"[A-Z]{3}", subtotal_currency) else None)
    if currency is None:
        raise StoreUnavailableError("The store returned an unreadable cart.")
    return Cart(id=node["id"], currency=currency, lines=lines, checkout_url=node.get("checkoutUrl"))

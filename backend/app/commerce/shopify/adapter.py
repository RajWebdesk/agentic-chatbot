"""The Shopify store adapter: our common CommerceAdapter contract, answered by Shopify.

Products use the Storefront API (what customers can see), never the Admin API (D-048), so draft and
unpublished products and private merchant data are out of reach by design. The ONE exception, approved in D-085, is
`ShopifyOrdersAdapter` below: order lookup needs the Admin API, with its own separate token, used for nothing else.
"""

import logging
from collections.abc import Mapping

from app.commerce.adapter import Capability, CartNotFoundError, CartRefusedError, StoreAuthenticationError, reads_store
from app.commerce.matching import options_match
from app.commerce.models import (
    MAX_CART_LINES,
    MAX_LINE_QUANTITY,
    Cart,
    CartChange,
    InventoryInfo,
    Order,
    Product,
    ProductSummary,
    SearchCriteria,
    SearchResult,
    collect_options,
)
from app.commerce.shopify import carts, orders
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.commerce.shopify.mapping import (
    MAX_VARIANTS,
    PRODUCT_GID,
    PictureListing,
    StorePicture,
    build_search_text,
    passes_filters,
    product_pictures,
    search_words,
    to_product,
    to_summary,
)

logger = logging.getLogger(__name__)

PARTLY_CHANGED = "Only part of that cart change was made: the store refused the rest. Show the cart before trying again."

_SEARCH = """
query SearchProducts($query: String!, $first: Int!, $sortKey: ProductSortKeys!, $reverse: Boolean!) {
  products(first: $first, query: $query, sortKey: $sortKey, reverse: $reverse) {
    pageInfo { hasNextPage }
    nodes {
      id handle title description productType availableForSale
      featuredImage { url }
      priceRange {
        minVariantPrice { amount currencyCode }
        maxVariantPrice { amount currencyCode }
      }
    }
  }
}
"""

_PRODUCT_FIELDS = """
      id handle title description productType availableForSale
      featuredImage { url }
      priceRange {
        minVariantPrice { amount currencyCode }
        maxVariantPrice { amount currencyCode }
      }
      variants(first: %d) {
        nodes {
          id title availableForSale %s
          price { amount currencyCode }
          selectedOptions { name value }
        }
        pageInfo { hasNextPage }
      }
"""


# Every product's pictures (each design's, the main one and the others in its gallery), small versions (app/pictures/).
_PICTURES = """
query ProductPictures($first: Int!, $after: String) {
  products(first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id title
      featuredImage { url(transform: {maxWidth: 600, maxHeight: 600}) }
      images(first: 10) { nodes { url(transform: {maxWidth: 600, maxHeight: 600}) } }
      variants(first: 100) {
        nodes {
          selectedOptions { name value }
          image { url(transform: {maxWidth: 600, maxHeight: 600}) }
        }
      }
    }
  }
}
"""

_PRODUCTS_BY_IDS = """
query ProductsByIds($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on Product {
      id handle title description productType availableForSale
      featuredImage { url }
      priceRange {
        minVariantPrice { amount currencyCode }
        maxVariantPrice { amount currencyCode }
      }
    }
  }
}
"""

PICTURE_PAGE_SIZE = 10
MAX_PICTURED_PRODUCTS = 2000


def _product_query(with_inventory: bool) -> str:
    fields = _PRODUCT_FIELDS % (MAX_VARIANTS, "quantityAvailable" if with_inventory else "")
    return "query ProductById($id: ID!) { node(id: $id) { ... on Product {" + fields + "} } }"


class ShopifyCommerceAdapter:
    def __init__(self, client: ShopifyStorefrontClient, *, expose_quantities: bool = False) -> None:
        self._client = client
        self._expose_quantities = expose_quantities
        # Learned on the first call: does this connection's token allow reading stock?
        self._inventory_allowed = True

    @property
    def capabilities(self) -> frozenset[Capability]:
        """What the Shopify Storefront API gives us here. Exact stock counts are only offered when the store
        allows showing them (EXPOSE_EXACT_STOCK) and its token is allowed to read them."""
        supported = {
            Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.PRICE_SORTING,
            Capability.CART_READ, Capability.CART_WRITE,
        }
        if self._expose_quantities and self._inventory_allowed:
            supported.add(Capability.EXACT_STOCK_QUANTITIES)
        return frozenset(supported)

    # --- the CommerceAdapter contract ---

    @reads_store
    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        has_price_filter = criteria.min_price_minor is not None or criteria.max_price_minor is not None
        bounds = {str(v // 100) for v in (criteria.min_price_minor, criteria.max_price_minor) if v is not None}
        words = search_words(criteria.query, criteria.category, drop_numbers=has_price_filter, price_numbers=bounds)
        first = min(criteria.limit * 2, 20)  # a few extra, in case filters remove some
        if criteria.sort == "relevance":
            sort_key, reverse = ("RELEVANCE" if words else "PRICE"), False
        else:
            sort_key, reverse = "PRICE", criteria.sort == "price_desc"

        nodes, has_next = self._run_search(build_search_text(criteria, words, any_word=False), first, sort_key, reverse)
        exact = True
        if not nodes and len(words) > 1:
            # Nothing matched every word: try any word, and say the matches are partial.
            nodes, has_next = self._run_search(build_search_text(criteria, words, any_word=True), first, sort_key, reverse)
            exact = False if nodes else True

        summaries = [s for s in (to_summary(n, self._client.shop_domain) for n in nodes) if s is not None]
        matched = [s for s in summaries if passes_filters(s, criteria)]
        if not matched:
            exact = True
        return SearchResult(
            products=matched[: criteria.limit],
            total_matches=len(matched),
            exact_match=exact,
            more_available=has_next or len(matched) > criteria.limit,
        )

    @reads_store
    def get_product(self, product_id: str) -> Product | None:
        if not PRODUCT_GID.fullmatch(product_id):
            return None  # not a Shopify product id: do not even ask the store
        node = self._fetch_product_node(product_id)
        if not isinstance(node, dict):
            return None  # unknown, unpublished or not visible to the storefront
        return to_product(node, self._client.shop_domain, expose_quantities=self._expose_quantities)

    @reads_store
    def check_inventory(
        self, product_id: str, options: Mapping[str, str] | None = None
    ) -> InventoryInfo | None:
        product = self.get_product(product_id)
        if product is None:
            return None
        wanted = {k.lower(): v.lower() for k, v in (options or {}).items() if v}
        matching = [v for v in product.variants if options_match(v.options, wanted)]
        return InventoryInfo(
            product_id=product.id,
            product_title=product.title,
            in_stock=any(v.in_stock for v in matching),
            variants=matching,
            available_options=collect_options(product.variants),
            variants_truncated=product.variants_truncated,
        )

    # --- pictures (app/pictures/): not part of the common contract, only Shopify for now ---

    @reads_store
    def list_pictures(self) -> PictureListing:
        """The pictures of every product customers can see. `complete` is False when the store has more than we read."""
        pictures: list[StorePicture] = []
        listed: set[str] = set()
        after: str | None = None
        while True:
            data = self._client.query(_PICTURES, {"first": PICTURE_PAGE_SIZE, "after": after})
            products = data.get("products") or {}
            for node in products.get("nodes") or []:
                found = product_pictures(node)
                if found is not None:
                    listed.add(node["id"])
                    pictures.extend(found)
            page = products.get("pageInfo") or {}
            if not page.get("hasNextPage"):
                return PictureListing(pictures, frozenset(listed), complete=True)
            after = page.get("endCursor")
            if not after or len(listed) >= MAX_PICTURED_PRODUCTS:
                return PictureListing(pictures, frozenset(listed), complete=False)

    @reads_store
    def products_by_ids(self, product_ids: list[str]) -> list[ProductSummary]:
        """Price and stock of these products now, in the order asked; ones customers cannot see are left out."""
        wanted = [p for p in product_ids if PRODUCT_GID.fullmatch(p)]
        if not wanted:
            return []
        nodes = self._client.query(_PRODUCTS_BY_IDS, {"ids": wanted}).get("nodes") or []
        summaries = (to_summary(n, self._client.shop_domain) for n in nodes)
        return [s for s in summaries if s is not None]

    # --- carts (Phase 9, task 9.8): the Storefront API cart; the customer pays on Shopify's own checkout page ---

    @reads_store
    def get_cart(self, cart_id: str) -> Cart | None:
        if not carts.CART_GID.fullmatch(cart_id):
            return None  # not a Shopify cart id: do not even ask the store
        node = self._client.query(carts.GET_CART, {"id": cart_id}).get("cart")
        return carts.map_cart(node) if node else None

    @reads_store
    def create_cart(self, changes: list[CartChange]) -> Cart:
        if not changes or any(change.op != "add" for change in changes):
            raise CartRefusedError("A new cart can only be started by adding items.")
        self._check_resulting_cart(None, changes)
        lines = [{"merchandiseId": c.variant_id, "quantity": c.quantity} for c in changes]
        return self._cart_from(self._client.query(carts.CREATE_CART, {"lines": lines}), "cartCreate")

    @reads_store
    def change_cart(self, cart_id: str, changes: list[CartChange]) -> Cart:
        current = self.get_cart(cart_id)
        if current is None:
            raise CartNotFoundError("That cart could not be found.")
        self._check_resulting_cart(current, changes)
        result = current
        # Removals first, then quantity changes, then additions: stock and size limits are never exceeded halfway.
        removes = [c.line_id for c in changes if c.op == "remove"]
        updates = [{"id": c.line_id, "quantity": c.quantity} for c in changes if c.op == "set_quantity"]
        adds = [{"merchandiseId": c.variant_id, "quantity": c.quantity} for c in changes if c.op == "add"]
        done = False
        try:
            if removes:
                result = self._cart_from(self._client.query(carts.REMOVE_LINES, {"id": cart_id, "ids": removes}), "cartLinesRemove")
                done = True
            if updates:
                result = self._cart_from(self._client.query(carts.UPDATE_LINES, {"id": cart_id, "lines": updates}), "cartLinesUpdate")
                done = True
            if adds:
                result = self._cart_from(self._client.query(carts.ADD_LINES, {"id": cart_id, "lines": adds}), "cartLinesAdd")
        except CartRefusedError as exc:
            if done:
                raise CartRefusedError(PARTLY_CHANGED) from exc
            raise
        return result  # what the store answered after the last change: its own view, not what we asked for

    def _check_resulting_cart(self, current: Cart | None, changes: list[CartChange]) -> None:
        """Refuse a bad change BEFORE the store is touched: unknown lines, too many, unavailable items."""
        held: dict[str, int] = {}  # line id -> quantity
        variant_of: dict[str, str] = {}
        for line in current.lines if current else []:
            held[line.line_id], variant_of[line.line_id] = line.quantity, line.variant_id
        new_variants: dict[str, int] = {}
        for change in changes:
            if change.op == "add":
                if not carts.VARIANT_GID.fullmatch(change.variant_id or ""):
                    raise CartRefusedError("That product could not be found.")
                new_variants[change.variant_id] = new_variants.get(change.variant_id, 0) + (change.quantity or 0)
            elif change.line_id not in held:
                raise CartRefusedError("That item is not in the cart.")
            elif change.op == "remove":
                del held[change.line_id]
            else:
                held[change.line_id] = change.quantity or 0
        totals: dict[str, int] = {}
        for line_id, quantity in held.items():
            totals[variant_of[line_id]] = totals.get(variant_of[line_id], 0) + quantity
        for variant, quantity in new_variants.items():
            totals[variant] = totals.get(variant, 0) + quantity
        if any(quantity > MAX_LINE_QUANTITY for quantity in totals.values()):
            raise CartRefusedError(f"At most {MAX_LINE_QUANTITY} of one item can be in a cart.")
        if len(totals) > MAX_CART_LINES:
            raise CartRefusedError("The cart is full.")
        if new_variants:  # one question to the store: are these still on sale right now (task 9.14)
            nodes = self._client.query(carts.VARIANTS_AVAILABLE, {"ids": list(new_variants)}).get("nodes") or []
            available = {n.get("id"): bool(n.get("availableForSale")) for n in nodes if isinstance(n, dict) and n.get("id")}
            for variant in new_variants:
                if variant not in available:
                    raise CartRefusedError("That product could not be found.")
                if not available[variant]:
                    raise CartRefusedError("That item is out of stock right now.")

    def _cart_from(self, data: dict, key: str) -> Cart:
        payload = data.get(key) or {}
        if payload.get("userErrors"):
            logger.warning("Shopify refused a cart change (%d messages)", len(payload["userErrors"]))
            raise CartRefusedError("The store did not accept that cart change.")
        return carts.map_cart(payload.get("cart"))

    # --- helpers ---

    def _run_search(self, text: str, first: int, sort_key: str, reverse: bool) -> tuple[list, bool]:
        data = self._client.query(
            _SEARCH, {"query": text, "first": first, "sortKey": sort_key, "reverse": reverse}
        )
        products = data.get("products") or {}
        nodes = products.get("nodes") or []
        has_next = bool((products.get("pageInfo") or {}).get("hasNextPage"))
        return (nodes if isinstance(nodes, list) else []), has_next

    def _fetch_product_node(self, product_id: str):
        try:
            data = self._client.query(_product_query(self._inventory_allowed), {"id": product_id})
        except StoreAuthenticationError:
            if not self._inventory_allowed:
                raise
            # The token may simply lack permission to read stock levels: ask again without them.
            logger.warning("Shopify refused the stock-level field; continuing without exact stock")
            self._inventory_allowed = False
            data = self._client.query(_product_query(False), {"id": product_id})
        return data.get("node")


class ShopifyOrdersAdapter(ShopifyCommerceAdapter):
    """The Shopify adapter plus order lookup, for a project whose connection also holds the order-reading Admin token.

    A separate class (not a switch inside the first) so that a project WITHOUT that token has no order methods at all, and
    the capability check in `app/commerce/adapter.py` stays honest about what the store can do."""

    def __init__(self, client: ShopifyStorefrontClient, admin_client: ShopifyStorefrontClient, **kwargs) -> None:
        super().__init__(client, **kwargs)
        self._admin = admin_client

    @property
    def capabilities(self) -> frozenset[Capability]:
        return super().capabilities | {Capability.ORDER_LOOKUP, Capability.SHIPMENT_TRACKING}

    @reads_store
    def find_order(self, order_number: str, contact: str) -> Order | None:
        query = orders.search_text(order_number)
        if query is None:
            return None  # not a plausible order number: same answer as "no such order"
        data = self._admin.query(orders.ORDER_QUERY, {"query": query})
        nodes = (data.get("orders") or {}).get("nodes") or []
        owned = orders.pick_owned_order(nodes, order_number, contact)
        return orders.map_order(owned, with_shipments=True) if owned else None

    @reads_store
    def get_order(self, order_number: str) -> Order | None:
        query = orders.search_text(order_number)
        if query is None:
            return None
        data = self._admin.query(orders.ORDER_QUERY, {"query": query})
        found = orders.pick_exact_order((data.get("orders") or {}).get("nodes") or [], order_number)
        return orders.map_order(found, with_shipments=True) if found else None

"""The Shopify store adapter: our common CommerceAdapter contract, answered by Shopify.

Uses the Storefront API (what customers can see), never the Admin API (D-048), so draft and
unpublished products and private merchant data are out of reach by design.
"""

import logging
from collections.abc import Mapping

from app.commerce.adapter import Capability, StoreAuthenticationError
from app.commerce.models import (
    InventoryInfo,
    Product,
    SearchCriteria,
    SearchResult,
    Variant,
    collect_options,
)
from app.commerce.shopify.client import ShopifyStorefrontClient
from app.commerce.shopify.mapping import (
    MAX_VARIANTS,
    PRODUCT_GID,
    build_search_text,
    passes_filters,
    search_words,
    to_product,
    to_summary,
)

logger = logging.getLogger(__name__)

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
        supported = {Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.PRICE_SORTING}
        if self._expose_quantities and self._inventory_allowed:
            supported.add(Capability.EXACT_STOCK_QUANTITIES)
        return frozenset(supported)

    # --- the CommerceAdapter contract ---

    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        has_price_filter = criteria.min_price_minor is not None or criteria.max_price_minor is not None
        words = search_words(criteria.query, criteria.category, drop_numbers=has_price_filter)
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

    def get_product(self, product_id: str) -> Product | None:
        if not PRODUCT_GID.fullmatch(product_id):
            return None  # not a Shopify product id: do not even ask the store
        node = self._fetch_product_node(product_id)
        if not isinstance(node, dict):
            return None  # unknown, unpublished or not visible to the storefront
        return to_product(node, self._client.shop_domain, expose_quantities=self._expose_quantities)

    def check_inventory(
        self, product_id: str, options: Mapping[str, str] | None = None
    ) -> InventoryInfo | None:
        product = self.get_product(product_id)
        if product is None:
            return None
        wanted = {k.lower(): v.lower() for k, v in (options or {}).items() if v}
        matching = [v for v in product.variants if _variant_matches(v, wanted)]
        return InventoryInfo(
            product_id=product.id,
            product_title=product.title,
            in_stock=any(v.in_stock for v in matching),
            variants=matching,
            available_options=collect_options(product.variants),
        )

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


def _variant_matches(variant: Variant, wanted: Mapping[str, str]) -> bool:
    have = {k.lower(): v.lower() for k, v in variant.options.items()}
    return all(have.get(key) == value for key, value in wanted.items())

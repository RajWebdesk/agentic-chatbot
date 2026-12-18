"""The Magento / Adobe Commerce store adapter (Phase 9, tasks 9.2 and 9.5; D-085): our common contract, answered by Magento.

Catalogue, order lookup and shipment tracking, through ONE integration token. NO carts: a Magento guest cart belongs to the shopper's
browser session on the store, so there is no link we could hand over that opens it; the adapter says so honestly (the capability is
not declared) instead of making one up. Orders are found by the order number (Magento's increment id) plus the billing email or
phone, exactly like the other platforms: the contact is compared by our code and never appears in a result.

Written against the documentation, NOT yet against a real instance: the field names are marked in `mapping.py`.
"""

import logging
from collections.abc import Mapping
from datetime import datetime, timezone

from app.commerce.adapter import Capability, StoreUnavailableError
from app.commerce.contact import contact_matches
from app.commerce.magento import mapping
from app.commerce.magento.client import MagentoClient, search_params
from app.commerce.models import InventoryInfo, Order, Product, SearchCriteria, SearchResult, collect_options
from app.commerce.shopify.mapping import clean_text

logger = logging.getLogger(__name__)

_UNANSWERED = "The store could not answer that request."
MAX_CONFIGURABLE_LOOKUPS = 10  # one extra call per configurable product in a result list


def _now() -> datetime:
    return datetime.now(timezone.utc)


class MagentoAdapter:
    def __init__(self, client: MagentoClient, *, expose_quantities: bool = False, clock=_now) -> None:
        self._client = client
        self._expose_quantities = expose_quantities
        self._clock = clock
        self._info: mapping.StoreInfo | None = None

    @property
    def capabilities(self) -> frozenset[Capability]:
        supported = {Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.ORDER_LOOKUP, Capability.SHIPMENT_TRACKING}
        if self._expose_quantities:
            supported.add(Capability.EXACT_STOCK_QUANTITIES)
        return frozenset(supported)

    # ---------------------------------------------------------------- helpers

    def _store(self) -> mapping.StoreInfo:
        if self._info is None:
            status, data = self._client.get("store/storeConfigs")
            try:
                if status != 200:
                    raise ValueError("not readable")
                self._info = mapping.map_store(data)
            except ValueError as exc:
                raise StoreUnavailableError("The store's details could not be read.") from exc
        return self._info

    def _children(self, sku: str) -> list:
        status, data = self._client.get(f"configurable-products/{sku}/children")
        if status in (404, 204):
            return []
        if status != 200 or not isinstance(data, list):
            raise StoreUnavailableError(_UNANSWERED)
        return data

    def _product(self, node: dict) -> Product | None:
        children = self._children(node["sku"]) if node.get("type_id") == "configurable" and mapping.SKU.fullmatch(str(node.get("sku"))) else []
        return mapping.to_product(node, children, self._store(), now=self._clock(), expose_quantities=self._expose_quantities)

    # ---------------------------------------------------------------- the product contract

    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        self._store()
        groups = [
            [("status", "1", "eq")], [("visibility", "2,3,4", "in")], [("type_id", "simple,configurable", "in")],
        ]
        words = [clean_text(w, 40) for w in ((criteria.query or "") + " " + (criteria.category or "")).split()[:8]]
        groups += [[("name", f"%{w.replace('%', '')}%", "like")] for w in words if w.replace("%", "")]
        fetched = min(criteria.limit * 2, 20)
        status, data = self._client.get("products", **search_params(groups, page_size=fetched))
        if status == 404:
            return SearchResult(products=[], total_matches=0)
        items = data.get("items") if isinstance(data, dict) else None
        if status != 200 or not isinstance(items, list):
            raise StoreUnavailableError(_UNANSWERED)
        summaries, lookups = [], 0
        for node in items[:fetched]:
            if not mapping.is_listed(node):
                continue
            if node.get("type_id") == "configurable":
                lookups += 1
                if lookups > MAX_CONFIGURABLE_LOOKUPS:
                    continue
            product = self._product(node)
            if product is not None:
                summaries.append(mapping.to_summary(product, node))
        matched = [s for s in summaries if mapping.passes_filters(s, criteria)]
        total = data.get("total_count")
        return SearchResult(
            products=matched[: criteria.limit], total_matches=len(matched), exact_match=True,
            # the store may hold more than this page, and price limits are applied here, so nothing may be claimed as "the cheapest"
            more_available=len(matched) > criteria.limit or (isinstance(total, int) and total > len(items)) or lookups > MAX_CONFIGURABLE_LOOKUPS,
        )

    def get_product(self, product_id: str) -> Product | None:
        if not mapping.SKU.fullmatch(product_id):
            return None  # not a SKU we would ever have given out: do not even ask the store
        status, data = self._client.get(f"products/{product_id}")
        if status in (404, 204) or data is None:
            return None
        if status != 200 or not isinstance(data, dict):
            raise StoreUnavailableError(_UNANSWERED)
        return self._product(data)

    def check_inventory(self, product_id: str, options: Mapping[str, str] | None = None) -> InventoryInfo | None:
        product = self.get_product(product_id)
        if product is None:
            return None
        wanted = [v.lower() for v in (options or {}).values() if v]
        # Magento's option codes are not translated (see mapping.py), so a wanted size or colour is looked for in the variant's name.
        matching = [v for v in product.variants if all(w in v.title.lower().replace("-", " ").split() or w in v.title.lower() for w in wanted)]
        return InventoryInfo(
            product_id=product.id, product_title=product.title, in_stock=any(v.in_stock for v in matching), variants=matching,
            available_options=collect_options(product.variants),
        )

    # ---------------------------------------------------------------- orders and shipments

    def _read_order(self, order_number: str) -> dict | None:
        number = mapping.order_number_for(order_number)
        if number is None:
            return None
        status, data = self._client.get("orders", **search_params([[("increment_id", number, "eq")]], page_size=1))
        items = data.get("items") if isinstance(data, dict) else None
        if status != 200 or not isinstance(items, list):
            raise StoreUnavailableError(_UNANSWERED)
        found = items[0] if items and isinstance(items[0], dict) else None
        return found if found is not None and found.get("increment_id") == number else None  # a loosely matching answer is not a match

    def _finish_order(self, raw: dict) -> Order:
        entity = raw.get("entity_id")
        shipments = None
        if isinstance(entity, int) and not isinstance(entity, bool):
            status, shipments = self._client.get("shipments", **search_params([[("order_id", str(entity), "eq")]], page_size=10))
            if status != 200 and status != 404:
                raise StoreUnavailableError(_UNANSWERED)
        try:
            return mapping.map_order(raw, shipments)
        except ValueError as exc:
            logger.error("A Magento order could not be read")
            raise StoreUnavailableError("The store returned an unreadable order.") from exc

    def find_order(self, order_number: str, contact: str) -> Order | None:
        raw = self._read_order(order_number)
        if raw is None:
            return None
        billing = raw.get("billing_address") if isinstance(raw.get("billing_address"), dict) else {}
        if not contact_matches(contact, raw.get("customer_email"), billing.get("telephone")):
            return None  # wrong contact and unknown order look the same
        return self._finish_order(raw)

    def get_order(self, order_number: str) -> Order | None:
        raw = self._read_order(order_number)
        return self._finish_order(raw) if raw else None

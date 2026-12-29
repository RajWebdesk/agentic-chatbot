"""The BigCommerce store adapter (Phase 9, tasks 9.3 and 9.5; D-085): our common contract, answered by BigCommerce.

Catalogue (Catalog v3), orders and shipments (Orders v2) and carts (Carts v3), through ONE API account. Orders are looked up
by the order number (BigCommerce's order id) plus the billing email or phone, exactly like Shopify: the contact is compared by
our code and never appears in a result. Carts: the customer pays on BigCommerce's own checkout page.

Written against the documentation, NOT yet against a real sandbox store: the field names are marked in `mapping.py`.
"""

import logging
from collections.abc import Mapping

from app.commerce.adapter import Capability, CartNotFoundError, CartRefusedError, StoreUnavailableError, reads_store
from app.commerce.bigcommerce import mapping
from app.commerce.bigcommerce.client import BigCommerceClient
from app.commerce.contact import contact_matches
from app.commerce.matching import options_match
from app.commerce.models import (
    MAX_CART_LINES,
    MAX_LINE_QUANTITY,
    Cart,
    CartChange,
    InventoryInfo,
    Order,
    Product,
    SearchCriteria,
    SearchResult,
    collect_options,
)

logger = logging.getLogger(__name__)

CART_INCLUDE = "redirect_urls,line_items.physical_items.options"
PRODUCT_INCLUDE = "variants,primary_image"
_CART_REFUSAL = "The store did not accept that cart change."
_PARTLY_CHANGED = "Only part of that cart change was made: the store refused the rest. Show the cart before trying again."


class BigCommerceAdapter:
    def __init__(self, client: BigCommerceClient, *, expose_quantities: bool = False) -> None:
        self._client = client
        self._expose_quantities = expose_quantities
        self._info: tuple[str, str] | None = None  # (currency, the store's own https address), learned on first use

    @property
    def capabilities(self) -> frozenset[Capability]:
        supported = {
            Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.PRICE_SORTING,
            Capability.ORDER_LOOKUP, Capability.SHIPMENT_TRACKING, Capability.CART_READ, Capability.CART_WRITE,
        }
        if self._expose_quantities:
            supported.add(Capability.EXACT_STOCK_QUANTITIES)
        return frozenset(supported)

    # ---------------------------------------------------------------- helpers

    def _store(self) -> tuple[str, str]:
        if self._info is None:
            status, data = self._client.get("v2/store")
            currency = (data or {}).get("currency") if isinstance(data, dict) else None
            address = (data or {}).get("secure_url") if isinstance(data, dict) else None
            if status != 200 or not isinstance(currency, str) or not mapping._CURRENCY.fullmatch(currency) \
                    or not isinstance(address, str) or not address.startswith("https://"):
                raise StoreUnavailableError("The store's details could not be read.")
            self._info = (currency, address)
        return self._info

    def _list(self, path: str, **params) -> list:
        """A V2 collection: a bare JSON list (204 when empty). Anything else is an error, never a silently shorter list."""
        status, data = self._client.get(path, **params)
        if status == 200 and isinstance(data, list):
            return data
        if status in (204, 404):
            return []
        raise StoreUnavailableError("The store could not answer that request.")

    def _product_node(self, product_id: str) -> dict | None:
        if not mapping.PRODUCT_ID.fullmatch(product_id):
            return None  # not a BigCommerce product id: do not even ask the store
        status, data = self._client.get(f"v3/catalog/products/{product_id}", include=PRODUCT_INCLUDE)
        if status == 404 or data is None:
            return None
        node = data.get("data") if isinstance(data, dict) else None
        if status != 200 or not isinstance(node, dict):
            raise StoreUnavailableError("The store could not answer that request.")
        return node

    # ---------------------------------------------------------------- the product contract

    @reads_store
    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        currency, address = self._store()
        params: dict = {"include": PRODUCT_INCLUDE, "is_visible": "true", "limit": min(criteria.limit * 2, 20)}
        words = " ".join(mapping.clean_text(w, 40) for w in ((criteria.query or "") + " " + (criteria.category or "")).split()[:8])
        if words.strip():
            params["keyword"] = words.strip()
        if criteria.sort != "relevance":
            params["sort"], params["direction"] = "price", "asc" if criteria.sort == "price_asc" else "desc"
        if criteria.max_price_minor is not None:
            params["price:max"] = f"{criteria.max_price_minor / 100:.2f}"
        if criteria.min_price_minor is not None:
            params["price:min"] = f"{criteria.min_price_minor / 100:.2f}"
        status, data = self._client.get("v3/catalog/products", **params)
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("data"), list):
            if status in (200, 404):
                return SearchResult(products=[], total_matches=0)
            raise StoreUnavailableError("The store could not answer that request.")
        summaries = [s for s in (mapping.to_summary(n, address, currency) for n in data["data"]) if s is not None]
        matched = [s for s in summaries if mapping.passes_filters(s, criteria)]
        total = ((data.get("meta") or {}).get("pagination") or {}).get("total")
        return SearchResult(
            products=matched[: criteria.limit],
            total_matches=len(matched),
            exact_match=True,
            more_available=len(matched) > criteria.limit or (isinstance(total, int) and total > len(data["data"])),
        )

    @reads_store
    def get_product(self, product_id: str) -> Product | None:
        node = self._product_node(product_id)
        if node is None:
            return None
        currency, address = self._store()
        return mapping.to_product(node, address, currency, expose_quantities=self._expose_quantities)

    @reads_store
    def check_inventory(self, product_id: str, options: Mapping[str, str] | None = None) -> InventoryInfo | None:
        product = self.get_product(product_id)
        if product is None:
            return None
        wanted = {k.lower(): v.lower() for k, v in (options or {}).items() if v}
        matching = [v for v in product.variants if options_match(v.options, wanted)]
        return InventoryInfo(
            product_id=product.id, product_title=product.title, in_stock=any(v.in_stock for v in matching),
            variants=matching, available_options=collect_options(product.variants),
            variants_truncated=product.variants_truncated,
        )

    # ---------------------------------------------------------------- orders and shipments

    def _read_order(self, order_number: str) -> tuple[dict, Order] | None:
        order_id = mapping.order_id_for(order_number)
        if order_id is None:
            return None
        status, raw = self._client.get(f"v2/orders/{order_id}")
        if status in (404, 204) or raw is None:
            return None
        if status != 200 or not isinstance(raw, dict):
            raise StoreUnavailableError("The store could not answer that request.")
        if raw.get("is_deleted"):
            return None
        return raw, None  # type: ignore[return-value]

    def _finish_order(self, raw: dict) -> Order:
        order_id = str(raw["id"])
        products = self._list(f"v2/orders/{order_id}/products", limit=250)
        shipments = self._list(f"v2/orders/{order_id}/shipments")
        try:
            return mapping.map_order(raw, products, shipments)
        except ValueError as exc:
            logger.error("A BigCommerce order could not be read")
            raise StoreUnavailableError("The store returned an unreadable order.") from exc

    @reads_store
    def find_order(self, order_number: str, contact: str) -> Order | None:
        found = self._read_order(order_number)
        if found is None:
            return None
        raw = found[0]
        billing = raw.get("billing_address") if isinstance(raw.get("billing_address"), dict) else {}
        if not contact_matches(contact, billing.get("email"), billing.get("phone")):
            return None  # wrong contact and unknown order look the same
        return self._finish_order(raw)

    @reads_store
    def get_order(self, order_number: str) -> Order | None:
        found = self._read_order(order_number)
        return self._finish_order(found[0]) if found else None

    # ---------------------------------------------------------------- carts

    def _checkout_url(self, cart_id: str, data: dict) -> str | None:
        urls = data.get("redirect_urls")
        if isinstance(urls, dict) and isinstance(urls.get("checkout_url"), str):
            return urls["checkout_url"]
        status, made = self._client.request("POST", f"v3/carts/{cart_id}/redirect_urls")
        found = ((made or {}).get("data") or {}).get("checkout_url") if isinstance(made, dict) else None
        return found if status in (200, 201) and isinstance(found, str) else None

    def _to_cart(self, payload) -> Cart:
        data = payload.get("data") if isinstance(payload, dict) else None
        try:
            if not isinstance(data, dict) or not isinstance(data.get("id"), str):
                raise ValueError("unreadable cart")
            has_items = any((data.get("line_items") or {}).get(g) for g in ("physical_items", "digital_items"))
            return mapping.map_cart(data, self._checkout_url(data["id"], data) if has_items else None)
        except ValueError as exc:
            logger.error("A BigCommerce cart could not be read")
            raise StoreUnavailableError("The store returned an unreadable cart.") from exc

    @reads_store
    def get_cart(self, cart_id: str) -> Cart | None:
        if not mapping.CART_ID.fullmatch(cart_id):
            return None  # not a BigCommerce cart id: do not even ask the store
        status, payload = self._client.get(f"v3/carts/{cart_id}", include=CART_INCLUDE)
        if status in (404, 204) or payload is None:
            return None
        if status != 200:
            raise StoreUnavailableError("The store could not answer that request.")
        return self._to_cart(payload)

    @reads_store
    def create_cart(self, changes: list[CartChange]) -> Cart:
        if not changes or any(change.op != "add" for change in changes):
            raise CartRefusedError("A new cart can only be started by adding items.")
        self._check_resulting_cart(None, changes)
        status, payload = self._client.request("POST", f"v3/carts?include={CART_INCLUDE}", body={"line_items": [_line(c) for c in changes]})
        if status not in (200, 201):
            raise CartRefusedError(_CART_REFUSAL)
        return self._to_cart(payload)

    @reads_store
    def change_cart(self, cart_id: str, changes: list[CartChange]) -> Cart:
        current = self.get_cart(cart_id)
        if current is None:
            raise CartNotFoundError("That cart could not be found.")
        self._check_resulting_cart(current, changes)
        lines = {line.line_id: line for line in current.lines}
        base = f"v3/carts/{cart_id}"
        done = 0
        for change in (c for c in changes if c.op == "remove"):
            status, _ = self._client.request("DELETE", f"{base}/items/{_item_id(change.line_id)}")
            if status not in (200, 204):
                raise CartRefusedError(_PARTLY_CHANGED if done else _CART_REFUSAL)
            done += 1
        for change in (c for c in changes if c.op == "set_quantity"):
            line = lines[change.line_id]
            product_id, variant_id = line.variant_id.split(":")
            status, _ = self._client.request(
                "PUT", f"{base}/items/{_item_id(change.line_id)}",
                body={"line_item": {"quantity": change.quantity, "product_id": int(product_id), "variant_id": int(variant_id)}},
            )
            if status != 200:
                raise CartRefusedError(_PARTLY_CHANGED if done else _CART_REFUSAL)
            done += 1
        adds = [c for c in changes if c.op == "add"]
        if adds:
            status, _ = self._client.request("POST", f"{base}/items", body={"line_items": [_line(c) for c in adds]})
            if status not in (200, 201):
                raise CartRefusedError(_PARTLY_CHANGED if done else _CART_REFUSAL)
        # Read back: the answer is what the store holds now. BigCommerce deletes a cart whose last item was removed.
        after = self.get_cart(cart_id)
        return after if after is not None else Cart(id=cart_id, currency=current.currency, lines=[], checkout_url=None)

    def _check_resulting_cart(self, current: Cart | None, changes: list[CartChange]) -> None:
        """Refuse a bad change BEFORE the store is touched: unknown lines, too many, items that cannot be bought."""
        held: dict[str, int] = {}
        variant_of: dict[str, str] = {}
        for line in current.lines if current else []:
            held[line.line_id], variant_of[line.line_id] = line.quantity, line.variant_id
        added: dict[str, int] = {}
        for change in changes:
            if change.op == "add":
                if not mapping.VARIANT_ID.fullmatch(change.variant_id or ""):
                    raise CartRefusedError("That product could not be found.")
                added[change.variant_id] = added.get(change.variant_id, 0) + (change.quantity or 0)
            elif change.line_id not in held:
                raise CartRefusedError("That item is not in the cart.")
            elif change.op == "remove":
                del held[change.line_id]
            else:
                held[change.line_id] = change.quantity or 0
        totals: dict[str, int] = {}
        for line_id, quantity in held.items():
            totals[variant_of[line_id]] = totals.get(variant_of[line_id], 0) + quantity
        for variant, quantity in added.items():
            totals[variant] = totals.get(variant, 0) + quantity
        if any(q > MAX_LINE_QUANTITY for q in totals.values()):
            raise CartRefusedError(f"At most {MAX_LINE_QUANTITY} of one item can be in a cart.")
        if len(totals) > MAX_CART_LINES:
            raise CartRefusedError("The cart is full.")
        to_check = {v: q for v, q in totals.items() if v in added or any(c.op == "set_quantity" and variant_of.get(c.line_id) == v for c in changes)}
        nodes: dict[str, dict | None] = {}
        for variant, quantity in to_check.items():  # task 9.14: is it still on sale, and is there enough, right now
            product_id, variant_id = variant.split(":")
            if product_id not in nodes:
                nodes[product_id] = self._product_node(product_id)
            node = nodes[product_id]
            match = next((v for v in (node or {}).get("variants") or [] if isinstance(v, dict) and str(v.get("id")) == variant_id), None)
            if node is None or match is None or node.get("is_visible") is False:
                raise CartRefusedError("That product could not be found.")
            available, level = mapping._purchasable(node, match)
            if not available:
                raise CartRefusedError("That item is out of stock right now.")
            if level is not None and quantity > level:
                raise CartRefusedError("There is not enough stock for that.")


def _line(change: CartChange) -> dict:
    product_id, variant_id = (change.variant_id or "").split(":")
    return {"quantity": change.quantity, "product_id": int(product_id), "variant_id": int(variant_id)}


def _item_id(line_id: str | None) -> str:
    """A cart item id is a UUID made by the store; it goes into a path, so it is checked first."""
    if not line_id or not mapping.CART_ID.fullmatch(line_id):
        raise CartRefusedError("That item is not in the cart.")
    return line_id

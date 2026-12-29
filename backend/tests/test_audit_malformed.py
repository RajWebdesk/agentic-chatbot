"""Audit 2026-12-29: broken answers from a store. Each call may return nothing, or a safe store error. It may never crash.

No network and no store: the answers are handed straight to the adapters.
"""

import json

import pytest

from app.commerce.adapter import CommerceError
from app.commerce.bigcommerce.adapter import BigCommerceAdapter
from app.commerce.models import CartChange, SearchCriteria
from app.commerce.shopify.adapter import ShopifyOrdersAdapter
from app.commerce.shopify.client import ShopifyStorefrontClient

JUNK = [None, True, 0, -1, 1e308, "", "x" * 5000, [], [None], [1, "a"], {}, {"nodes": None}, {"nodes": "x"}, {"nodes": [None, 1, {}]}]
ROOTS = ["products", "node", "nodes", "cart", "orders", "shop", "cartCreate", "cartLinesAdd"]


class JunkShopify(ShopifyStorefrontClient):
    def __init__(self, status, body):
        self._domain, self._token, self._url = "a.myshopify.com", "t", "https://a.myshopify.com"
        self._status, self._body, self._sleep, self.last_error_messages = status, body, lambda seconds: None, []

    def _post(self, payload, headers):
        return self._status, self._body, None


def shopify_bodies():
    yield 200, b"not json"
    yield 200, b"[]"
    yield 200, b"\xff\xfe"
    yield 200, b"[" * 5000
    for status in (400, 401, 402, 403, 404, 429, 500, 502, 503, 302):
        yield status, b"{}"
    for junk in JUNK:
        yield 200, json.dumps(junk).encode()
        yield 200, json.dumps({"data": junk}).encode()
        for root in ROOTS:
            yield 200, json.dumps({"data": {root: junk}}).encode()
        yield 200, json.dumps({"data": {"products": {"nodes": [{"id": junk, "title": junk, "handle": junk, "priceRange": junk}]}}}).encode()
        yield 200, json.dumps({"data": {"node": {"id": junk, "title": "T", "handle": "h", "variants": junk, "priceRange": junk}}}).encode()
        yield 200, json.dumps({"data": {"cart": {"id": junk, "lines": junk, "cost": junk, "checkoutUrl": junk}}}).encode()
        yield 200, json.dumps({"data": {"orders": {"nodes": [{"name": "#1001", "email": "a@b.co", "createdAt": junk, "lineItems": junk,
                                                             "fulfillments": junk, "currentTotalPriceSet": junk}]}}}).encode()


GID = "gid://shopify/Product/1"
CART = "gid://shopify/Cart/abc"
CALLS = {
    "search": lambda a: a.search_products(SearchCriteria(query="board")),
    "product": lambda a: a.get_product(GID),
    "inventory": lambda a: a.check_inventory(GID, {"size": "S"}),
    "cart": lambda a: a.get_cart(CART),
    "new cart": lambda a: a.create_cart([CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=1)]),
    "find order": lambda a: a.find_order("1001", "a@b.co"),
    "get order": lambda a: a.get_order("1001"),
}


@pytest.mark.parametrize("name", CALLS)
def test_shopify_answers_that_make_no_sense_never_crash(name):
    crashed = []
    for status, body in shopify_bodies():
        client = JunkShopify(status, body)
        try:
            CALLS[name](ShopifyOrdersAdapter(client, client))
        except CommerceError:
            pass
        except Exception as error:  # noqa: BLE001
            crashed.append(f"{status} {body[:90]!r}: {type(error).__name__}")
    assert not crashed, f"{len(crashed)} crashes, first: {crashed[:5]}"


class JunkBigCommerce:
    def __init__(self, status, data):
        self._answer = (status, data)

    def get(self, path, **params):
        if path == "v2/store":
            return 200, {"currency": "USD", "secure_url": "https://shop.example"}
        return self._answer

    def request(self, method, path, **kwargs):
        return self._answer


def bigcommerce_answers():
    for status in (200, 201, 204, 401, 404, 429, 500):
        yield status, None
        for junk in JUNK:
            yield status, junk
            yield status, {"data": junk}
    for junk in JUNK:
        product = {"id": junk, "name": junk, "variants": junk, "custom_url": junk, "price": junk, "primary_image": junk}
        yield 200, {"data": [product]}
        yield 200, {"data": {**product, "id": 1, "name": "T"}}
        yield 200, {"data": {"id": "c", "currency": junk, "line_items": junk, "cart_amount": junk}}
        yield 200, {"id": 1001, "status_id": junk, "date_created": junk, "total_inc_tax": junk, "currency_code": junk,
                    "billing_address": {"email": "a@b.co"}, "items_shipped": junk}


BIG_CART = "11111111-2222-3333-4444-555555555555"
BIG_CALLS = {
    "search": lambda a: a.search_products(SearchCriteria(query="board")),
    "product": lambda a: a.get_product("1"),
    "inventory": lambda a: a.check_inventory("1", {"size": "S"}),
    "cart": lambda a: a.get_cart(BIG_CART),
    "new cart": lambda a: a.create_cart([CartChange(op="add", variant_id="1:2", quantity=1)]),
    "find order": lambda a: a.find_order("1001", "a@b.co"),
    "get order": lambda a: a.get_order("1001"),
}


@pytest.mark.parametrize("name", BIG_CALLS)
def test_bigcommerce_answers_that_make_no_sense_never_crash(name):
    crashed = []
    for status, data in bigcommerce_answers():
        try:
            BIG_CALLS[name](BigCommerceAdapter(JunkBigCommerce(status, data)))
        except CommerceError:
            pass
        except Exception as error:  # noqa: BLE001
            crashed.append(f"{status} {str(data)[:90]}: {type(error).__name__}")
    assert not crashed, f"{len(crashed)} crashes, first: {crashed[:5]}"

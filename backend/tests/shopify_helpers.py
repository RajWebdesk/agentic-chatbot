"""Test helpers: a fake Shopify (no network) that answers like the Storefront API does."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import httpx2

from app.commerce.shopify.client import ShopifyStorefrontClient
from app.stores.connections import StoreCredentials

DOMAIN = "agentic-chatbot-dev.myshopify.com"
TOKEN = "shpat_TEST_not_a_real_storefront_token_9876"
PROJECT = uuid.UUID("00000000-0000-0000-0000-000000000001")


def credentials(domain: str = DOMAIN, token: str = TOKEN, platform: str = "shopify") -> StoreCredentials:
    return StoreCredentials(PROJECT, platform, domain, "storefront_private", token)


def money(amount: str, currency: str = "INR") -> dict:
    return {"amount": amount, "currencyCode": currency}


def variant_node(number: int, options: dict[str, str], price: str = "1799.0", available: bool = True,
                 quantity: int | None = 10, currency: str = "INR") -> dict:
    node = {
        "id": f"gid://shopify/ProductVariant/{number}",
        "title": " / ".join(options.values()),
        "availableForSale": available,
        "price": money(price, currency),
        "selectedOptions": [{"name": k, "value": v} for k, v in options.items()],
    }
    if quantity is not None:
        node["quantityAvailable"] = quantity
    return node


def product_node(number: int, title: str, *, handle: str | None = None, description: str = "A product.",
                 product_type: str = "Shoes", price_from: str = "1499.0", price_to: str = "1799.0",
                 available: bool = True, variants: list[dict] | None = None, has_more_variants: bool = False,
                 currency: str = "INR") -> dict:
    return {
        "id": f"gid://shopify/Product/{number}",
        "handle": handle or title.lower().replace(" ", "-"),
        "title": title,
        "description": description,
        "productType": product_type,
        "availableForSale": available,
        "featuredImage": {"url": f"https://cdn.shopify.com/s/files/{number}.jpg"},
        "priceRange": {"minVariantPrice": money(price_from, currency), "maxVariantPrice": money(price_to, currency)},
        "variants": {"nodes": variants or [], "pageInfo": {"hasNextPage": has_more_variants}},
    }


SNEAKERS = product_node(
    101, "UrbanStride Canvas Sneakers", description="Casual canvas sneakers.", price_from="1799.0", price_to="1799.0",
    variants=[
        variant_node(1, {"Color": "Black", "Size": "8"}, quantity=10),
        variant_node(2, {"Color": "Black", "Size": "9"}, quantity=2),
        variant_node(3, {"Color": "White", "Size": "8"}, available=False, quantity=0),
    ],
)
SLIPONS = product_node(102, "FlexiSlip Slip-on Shoes", price_from="1499.0", price_to="1499.0",
                       variants=[variant_node(4, {"Color": "Black", "Size": "9"}, price="1499.0")])
RUNNING = product_node(103, "TrailMax Running Shoes", price_from="3499.0", price_to="3499.0",
                       variants=[variant_node(5, {"Color": "Blue", "Size": "9"}, price="3499.0")])


class FakeShopify:
    """Pretends to be Shopify. Records every request; answers can be set or scripted."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.search_results: Callable[[str], list[dict]] = lambda text: []
        self.products: dict[str, dict] = {}
        self.has_next_page = False  # does the store have more matching products than it sent?
        self.script: list[httpx2.Response | Exception] = []  # used first, in order, if not empty

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append({
            "url": str(request.url), "headers": dict(request.headers), "query": body["query"],
            "variables": body["variables"], "raw": request.content.decode("utf-8"),
        })
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        query = body["query"]
        if "SearchProducts" in query:
            return graphql({"products": {
                "nodes": self.search_results(body["variables"]["query"]),
                "pageInfo": {"hasNextPage": self.has_next_page},
            }})
        if "ProductById" in query:
            return graphql({"node": self.products.get(body["variables"]["id"])})
        cart_answer = self._cart(query, body["variables"])
        if cart_answer is not None:
            return cart_answer
        return httpx2.Response(400, json={"errors": [{"message": "unknown query"}]})


    # --- carts: a small stateful pretend Storefront cart (Phase 9) ---

    def with_catalogue(self) -> "FakeShopify":
        """Make this fake sell the three sample products, so search, details and carts all work."""
        for node in (SNEAKERS, SLIPONS, RUNNING):
            self.products[node["id"]] = node
        self.search_results = lambda text: [SNEAKERS, SLIPONS, RUNNING]
        return self

    def _variant(self, gid: str) -> dict | None:
        for product in self.products.values():
            for variant in product["variants"]["nodes"]:
                if variant["id"] == gid:
                    return {**variant, "product": product}
        return None

    def _cart_node(self, cart_id: str) -> dict:
        lines = []
        for line in self.carts[cart_id]:
            variant = self._variant(line["variant"])
            lines.append({
                "id": line["id"], "quantity": line["quantity"],
                "cost": {"amountPerQuantity": variant["price"]},
                "merchandise": {"id": variant["id"], "title": variant["title"], "product": {"title": variant["product"]["title"]}},
            })
        return {
            "id": cart_id, "cost": {"subtotalAmount": {"currencyCode": "INR"}}, "lines": {"nodes": lines},
            "checkoutUrl": f"https://{DOMAIN}/cart/c/{cart_id.split('/')[-1].split('?')[0]}" if lines else None,
        }

    def _cart(self, query: str, variables: dict) -> httpx2.Response | None:
        if not hasattr(self, "carts"):
            self.carts: dict[str, list[dict]] = {}
        self.refuse_next_cart_change = getattr(self, "refuse_next_cart_change", False)
        if "query Variants" in query:
            return graphql({"nodes": [
                {"id": i, "availableForSale": v["availableForSale"]} if (v := self._variant(i)) else None for i in variables["ids"]
            ]})
        if "query GetCart" in query:
            cart_id = variables["id"]
            return graphql({"cart": self._cart_node(cart_id) if cart_id in self.carts else None})
        if not any(word in query for word in ("CartCreate", "CartAdd", "CartUpdate", "CartRemove")):
            return None
        key = next(k for k in ("cartCreate", "cartLinesAdd", "cartLinesUpdate", "cartLinesRemove") if k in query)
        if self.refuse_next_cart_change:
            self.refuse_next_cart_change = False
            return graphql({key: {"cart": None, "userErrors": [{"message": "Not enough stock"}]}})
        if key == "cartCreate":
            cart_id = f"gid://shopify/Cart/c{len(self.carts) + 1}?key=k{len(self.carts) + 1}"
            self.carts[cart_id] = []
            self._add(cart_id, variables.get("lines") or [])
        else:
            cart_id = variables["id"]
            if cart_id not in self.carts:
                return graphql({key: {"cart": None, "userErrors": [{"message": "Cart not found"}]}})
            if key == "cartLinesAdd":
                self._add(cart_id, variables["lines"])
            elif key == "cartLinesUpdate":
                for change in variables["lines"]:
                    next(l for l in self.carts[cart_id] if l["id"] == change["id"])["quantity"] = change["quantity"]
            else:
                self.carts[cart_id] = [l for l in self.carts[cart_id] if l["id"] not in variables["ids"]]
        return graphql({key: {"cart": self._cart_node(cart_id), "userErrors": []}})

    def _add(self, cart_id: str, lines: list[dict]) -> None:
        for wanted in lines:
            existing = next((l for l in self.carts[cart_id] if l["variant"] == wanted["merchandiseId"]), None)
            if existing:
                existing["quantity"] += wanted["quantity"]
            else:
                n = len(self.carts[cart_id]) + 1
                self.carts[cart_id].append({"id": f"gid://shopify/CartLine/l{n}-{uuid.uuid4().hex[:6]}?cart={cart_id.split('/')[-1]}",
                                            "variant": wanted["merchandiseId"], "quantity": wanted["quantity"]})


def graphql(data: dict | None, errors: list[dict] | None = None, status: int = 200, headers: dict | None = None) -> httpx2.Response:
    document: dict = {"data": data}
    if errors is not None:
        document["errors"] = errors
    return httpx2.Response(status, json=document, headers=headers or {})


def make_client(fake: Callable, *, creds: StoreCredentials | None = None, sleep=lambda s: None,
                api_version: str | None = None) -> ShopifyStorefrontClient:
    http = httpx2.Client(transport=httpx2.MockTransport(fake))
    return ShopifyStorefrontClient(creds or credentials(), http_client=http, sleep=sleep, api_version=api_version)


# ---- the Admin API (orders), Phase 9 -------------------------------------------------------------------------------

ADMIN_TOKEN = "shpat_TEST_not_a_real_admin_token_5555"


def order_node(number: str = "1001", *, email: str | None = "customer.one@example.test", phone: str | None = "+91 90000 00001",
               tracking: bool = True, cancelled: bool = False) -> dict:
    return {
        "name": f"#{number}",
        "createdAt": (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),  # relative: the return window must not run out
        "cancelledAt": "2026-11-21T09:30:00Z" if cancelled else None,
        "displayFulfillmentStatus": "FULFILLED" if tracking else "UNFULFILLED",
        "displayFinancialStatus": "PAID",
        "email": email,
        "phone": phone,
        "currentTotalPriceSet": {"shopMoney": {"amount": "3598.0", "currencyCode": "INR"}},
        "lineItems": {"nodes": [{"title": "Trail Runner Shoes", "variantTitle": "Black / 9", "quantity": 2}]},
        "fulfillments": [{
            "displayStatus": "IN_TRANSIT",
            "estimatedDeliveryAt": "2026-11-28T00:00:00Z",
            "trackingInfo": [{"company": "Example Courier", "number": "EX123456789", "url": "https://track.example.test/EX123456789"}],
        }] if tracking else [],
    }


class FakeAdmin:
    """Pretends to be the Shopify Admin API. Answers an order search with the orders it was given."""

    def __init__(self, nodes: list[dict] | None = None) -> None:
        self.nodes = nodes if nodes is not None else [order_node()]
        self.requests: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append({"url": str(request.url), "headers": dict(request.headers), "variables": body["variables"], "raw": request.content.decode("utf-8")})
        wanted = str(body["variables"].get("query", "")).removeprefix("name:")
        return graphql({"orders": {"nodes": [n for n in self.nodes if wanted and wanted in n["name"]]}})


def make_admin_client(fake: Callable | None = None):
    from app.commerce.shopify.client import ShopifyAdminClient

    http = httpx2.Client(transport=httpx2.MockTransport(fake or FakeAdmin()))
    return ShopifyAdminClient(
        StoreCredentials(PROJECT, "shopify", DOMAIN, "admin_read_orders", ADMIN_TOKEN), http_client=http, sleep=lambda s: None
    )

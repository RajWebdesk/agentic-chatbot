"""Test helpers: a fake Shopify (no network) that answers like the Storefront API does."""

import json
import uuid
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
        return httpx2.Response(400, json={"errors": [{"message": "unknown query"}]})


def graphql(data: dict | None, errors: list[dict] | None = None, status: int = 200, headers: dict | None = None) -> httpx2.Response:
    document: dict = {"data": data}
    if errors is not None:
        document["errors"] = errors
    return httpx2.Response(status, json=document, headers=headers or {})


def make_client(fake: Callable, *, creds: StoreCredentials | None = None, sleep=lambda s: None,
                api_version: str | None = None) -> ShopifyStorefrontClient:
    http = httpx2.Client(transport=httpx2.MockTransport(fake))
    return ShopifyStorefrontClient(creds or credentials(), http_client=http, sleep=sleep, api_version=api_version)

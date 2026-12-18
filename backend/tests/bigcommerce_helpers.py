"""Test helpers: a fake BigCommerce (no network) that answers like its REST API is documented to (Phase 9, step 6)."""

import json
import re
import uuid
from typing import Any

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx2

from app.commerce.bigcommerce.client import BigCommerceClient
from app.stores.connections import StoreCredentials

HASH = "abc123xyz"
TOKEN = "bc_TEST_not_a_real_api_account_token_4242"
PROJECT = uuid.UUID("00000000-0000-0000-0000-000000000001")
STORE_URL = "https://bc-shop.example.test"


def credentials(store_hash: str = HASH, token: str = TOKEN) -> StoreCredentials:
    return StoreCredentials(PROJECT, "bigcommerce", store_hash, "api_account", token)


def option(name: str, label: str) -> dict:
    return {"option_display_name": name, "label": label}


def variant(pid: int, vid: int, options: dict[str, str], price: float, level: int = 10, *, disabled: bool = False) -> dict:
    return {
        "id": vid, "product_id": pid, "price": price, "calculated_price": price, "inventory_level": level,
        "purchasing_disabled": disabled, "option_values": [option(k.title(), v) for k, v in options.items()],
    }


def product(pid: int, name: str, price: float, variants: list[dict], *, description: str = "<p>A <b>great</b> product.</p>",
            tracking: str = "variant", visible: bool = True, availability: str = "available") -> dict:
    return {
        "id": pid, "name": name, "description": description, "price": price, "calculated_price": price, "is_visible": visible,
        "availability": availability, "inventory_tracking": tracking, "inventory_level": 0,
        "custom_url": {"url": f"/{name.lower().replace(' ', '-')}/", "is_customized": False},
        "primary_image": {"url_standard": f"https://cdn.example.test/{pid}.jpg"}, "variants": variants,
    }


CATALOGUE = [
    product(101, "UrbanStride Canvas Sneakers", 1799.0, [
        variant(101, 1, {"color": "Black", "size": "8"}, 1799.0, 10),
        variant(101, 2, {"color": "Black", "size": "9"}, 1799.0, 2),
        variant(101, 3, {"color": "White", "size": "8"}, 1799.0, 0),
    ]),
    product(102, "FlexiSlip Slip-on Shoes", 1499.0, [variant(102, 4, {"color": "Black", "size": "9"}, 1499.0, 8)]),
    product(103, "TrailMax Running Shoes", 3499.0, [variant(103, 5, {"color": "Blue", "size": "9"}, 3499.0, 5)]),
]

ORDERS = {
    "1001": {
        "id": 1001, "status_id": 2, "status": "Shipped", "date_created": format_datetime(datetime.now(timezone.utc) - timedelta(days=5)),
        "total_inc_tax": "3598.0000", "currency_code": "INR", "payment_status": "captured", "is_deleted": False,
        "billing_address": {"email": "customer.one@example.test", "phone": "+91 90000 00001", "first_name": "Private", "street_1": "1 Private Road"},
    },
    "1002": {
        "id": 1002, "status_id": 11, "status": "Awaiting Fulfillment", "date_created": format_datetime(datetime.now(timezone.utc) - timedelta(days=1)),
        "total_inc_tax": "1299.0000", "currency_code": "INR", "payment_status": "captured", "is_deleted": False,
        "billing_address": {"email": "customer.two@example.test", "phone": "+91 90000 00002"},
    },
}
ORDER_PRODUCTS = {"1001": [{"name": "Trail Runner Shoes", "quantity": 2}], "1002": [{"name": "Canvas Backpack", "quantity": 1}]}
SHIPMENTS = {"1001": [{"tracking_number": "EX123456789", "shipping_provider": "Example Courier", "tracking_link": "https://track.example.test/EX123456789"}]}


def reply(status: int, data: Any = None, headers: dict | None = None) -> httpx2.Response:
    return httpx2.Response(status, json=data, headers=headers or {}) if data is not None else httpx2.Response(status, headers=headers or {})


class FakeBigCommerce:
    """Pretends to be a BigCommerce store. Records every request; carts are stateful."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.products = {p["id"]: p for p in json.loads(json.dumps(CATALOGUE))}
        self.orders = json.loads(json.dumps(ORDERS))
        self.shipments = json.loads(json.dumps(SHIPMENTS))
        self.carts: dict[str, list[dict]] = {}
        self.script: list[httpx2.Response | Exception] = []
        self.include_redirect_urls = True
        self.refuse_cart_changes = False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else None
        path = request.url.path.split(f"/stores/{HASH}/", 1)[-1]
        self.requests.append({"method": request.method, "url": str(request.url), "path": path, "params": dict(request.url.params),
                              "headers": dict(request.headers), "body": body})
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        if request.method == "GET" and path == "v2/store":
            return reply(200, {"name": "BC Shop", "currency": "INR", "secure_url": STORE_URL})
        if path.startswith("v3/catalog/products"):
            return self._catalog(path, request.url.params)
        if path.startswith("v2/orders"):
            return self._orders(path)
        if path.startswith("v3/carts"):
            return self._carts(request.method, path, body)
        return reply(404, {"title": "not found"})

    def _catalog(self, path: str, params) -> httpx2.Response:
        parts = path.split("/")
        if len(parts) == 4:
            found = self.products.get(int(parts[3]))
            return reply(200, {"data": found}) if found else reply(404, {"title": "not found"})
        words = [w for w in params.get("keyword", "").lower().split() if w]
        listed = [p for p in self.products.values() if all(w in p["name"].lower() for w in words)]
        if params.get("sort") == "price":
            listed.sort(key=lambda p: p["calculated_price"], reverse=params.get("direction") == "desc")
        return reply(200, {"data": listed, "meta": {"pagination": {"total": len(listed)}}})

    def _orders(self, path: str) -> httpx2.Response:
        parts = path.split("/")
        order = self.orders.get(parts[2])
        if order is None:
            return reply(404, [{"status": 404}])
        if len(parts) == 3:
            return reply(200, order)
        if parts[3] == "products":
            return reply(200, ORDER_PRODUCTS.get(parts[2], []))
        shipments = self.shipments.get(parts[2])
        return reply(200, shipments) if shipments else reply(204)

    # --- carts ---

    def _view(self, cart_id: str) -> dict:
        items = self.carts[cart_id]
        return {"data": {
            "id": cart_id, "currency": {"code": "INR"},
            "line_items": {"physical_items": [
                {"id": i["id"], "product_id": i["product_id"], "variant_id": i["variant_id"], "name": self.products[i["product_id"]]["name"],
                 "quantity": i["quantity"], "list_price": i["price"], "sale_price": i["price"]} for i in items
            ], "digital_items": []},
            **({"redirect_urls": {"checkout_url": f"{STORE_URL}/checkout/{cart_id}"}} if self.include_redirect_urls else {}),
        }}

    def _price(self, pid: int, vid: int) -> float | None:
        product = self.products.get(pid)
        match = next((v for v in (product or {})["variants"] if v["id"] == vid), None) if product else None
        return match["calculated_price"] if match else None

    def _add(self, cart_id: str, lines: list[dict]) -> bool:
        for line in lines:
            price = self._price(line["product_id"], line["variant_id"])
            if price is None:
                return False
            existing = next((i for i in self.carts[cart_id] if i["variant_id"] == line["variant_id"]), None)
            if existing:
                existing["quantity"] += line["quantity"]
            else:
                self.carts[cart_id].append({"id": str(uuid.uuid4()), "product_id": line["product_id"], "variant_id": line["variant_id"],
                                            "quantity": line["quantity"], "price": price})
        return True

    def _carts(self, method: str, path: str, body: Any) -> httpx2.Response:
        if self.refuse_cart_changes and method != "GET":
            return reply(422, {"title": "refused", "detail": "secret store words"})
        parts = path.split("/")
        if len(parts) == 2 and method == "POST":
            cart_id = str(uuid.uuid4())
            self.carts[cart_id] = []
            if not self._add(cart_id, body["line_items"]):
                del self.carts[cart_id]
                return reply(422, {"title": "bad item"})
            return reply(201, self._view(cart_id))
        cart_id = parts[2]
        if cart_id not in self.carts:
            return reply(404, {"title": "not found"})
        if len(parts) == 3:
            return reply(200, self._view(cart_id)) if method == "GET" else reply(405)
        if parts[3] == "redirect_urls":
            return reply(201, {"data": {"checkout_url": f"{STORE_URL}/checkout/{cart_id}"}})
        if parts[3] != "items":
            return reply(404)
        if method == "POST":
            return reply(201, self._view(cart_id)) if self._add(cart_id, body["line_items"]) else reply(422)
        item = next((i for i in self.carts[cart_id] if i["id"] == parts[4]), None)
        if item is None:
            return reply(404)
        if method == "PUT":
            item["quantity"] = body["line_item"]["quantity"]
            return reply(200, self._view(cart_id))
        self.carts[cart_id].remove(item)
        if not self.carts[cart_id]:
            del self.carts[cart_id]  # BigCommerce deletes a cart whose last item is removed
            return reply(204)
        return reply(200, self._view(cart_id))


def make_client(fake=None, *, creds: StoreCredentials | None = None, sleep=lambda s: None) -> BigCommerceClient:
    return BigCommerceClient(creds or credentials(), http_client=httpx2.Client(transport=httpx2.MockTransport(fake or FakeBigCommerce())), sleep=sleep)

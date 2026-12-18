"""Test helpers: a fake Magento (no network) that answers like its REST API is documented to (Phase 9, step 7)."""

import json
import re
import uuid
from typing import Any

from datetime import datetime, timedelta, timezone

import httpx2

from app.commerce.magento.client import MagentoClient
from app.stores.connections import StoreCredentials

HOST = "magento-shop.example.test"
PUBLIC_IP = "93.184.216.34"
TOKEN = "mg_TEST_not_a_real_integration_token_4242"
PROJECT = uuid.UUID("00000000-0000-0000-0000-000000000001")
BASE = f"https://{HOST}/"
MEDIA = f"https://{HOST}/media/"


def credentials(host: str = HOST, token: str = TOKEN) -> StoreCredentials:
    return StoreCredentials(PROJECT, "magento", host, "integration_token", token)


def public_resolver(host: str) -> list[str]:
    return [PUBLIC_IP]


def stock(qty: float, *, in_stock: bool | None = None, manage: bool = True) -> dict:
    return {"stock_item": {"qty": qty, "is_in_stock": (qty > 0) if in_stock is None else in_stock, "manage_stock": manage}}


def node(pid: int, sku: str, name: str, price: float, *, qty: float | None = 10, type_id: str = "simple", visibility: int = 4,
         status: int = 1, attrs: dict | None = None, extension: dict | None = None) -> dict:
    custom = {"description": "<p>A <b>great</b> product.</p>", "short_description": "Great."}
    custom.update(attrs or {})
    return {
        "id": pid, "sku": sku, "name": name, "price": price, "status": status, "visibility": visibility, "type_id": type_id,
        "extension_attributes": extension if extension is not None else (stock(qty) if qty is not None else {}),
        "custom_attributes": [{"attribute_code": k, "value": v} for k, v in custom.items()],
        "media_gallery_entries": [{"file": f"/u/s/{sku.lower()}.jpg", "disabled": False}],
    }


CATALOGUE = [
    node(201, "UST-SNEAKER", "UrbanStride Canvas Sneakers", 1799.0, qty=10),
    node(202, "FLEXI-SLIP", "FlexiSlip Slip-on Shoes", 1499.0, qty=2),
    node(203, "TRAIL-RUN", "TrailMax Running Shoes", 0.0, type_id="configurable", extension={}),
]
CHILDREN = {
    "TRAIL-RUN": [
        node(301, "TRAIL-RUN-BLUE-9", "TrailMax Running Shoes-Blue-9", 3499.0, qty=5, visibility=1),
        node(302, "TRAIL-RUN-BLUE-10", "TrailMax Running Shoes-Blue-10", 3499.0, qty=0, visibility=1),
    ]
}

ORDERS = {
    "1001": {
        "entity_id": 501, "increment_id": "1001", "state": "complete", "status": "complete", "created_at": (datetime.now(timezone.utc) - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S"),
        "grand_total": 3598.0, "order_currency_code": "INR", "total_paid": 3598.0, "total_refunded": 0,
        "customer_email": "customer.one@example.test",
        "billing_address": {"telephone": "+91 90000 00001", "firstname": "Private", "street": ["1 Private Road"]},
        "items": [
            {"item_id": 1, "parent_item_id": None, "name": "Trail Runner Shoes", "qty_ordered": 2, "qty_shipped": 2, "qty_canceled": 0},
            {"item_id": 2, "parent_item_id": 1, "name": "Trail Runner Shoes-Black-9", "qty_ordered": 2, "qty_shipped": 0, "qty_canceled": 0},
        ],
    },
    "1002": {
        "entity_id": 502, "increment_id": "1002", "state": "new", "status": "pending", "created_at": (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S"),
        "grand_total": 1299.0, "order_currency_code": "INR", "total_paid": 0, "total_refunded": 0,
        "customer_email": "customer.two@example.test", "billing_address": {"telephone": "+91 90000 00002"},
        "items": [{"item_id": 3, "parent_item_id": None, "name": "Canvas Backpack", "qty_ordered": 1, "qty_shipped": 0, "qty_canceled": 0}],
    },
}
SHIPMENTS = {"501": [{"order_id": 501, "tracks": [{"track_number": "EX123456789", "title": "Example Courier", "carrier_code": "custom"}]}]}


def reply(status: int, data: Any = None) -> httpx2.Response:
    return httpx2.Response(status, json=data) if data is not None else httpx2.Response(status)


def _groups(params: dict[str, str]) -> list[list[tuple[str, str, str]]]:
    found: dict[tuple[int, int], dict[str, str]] = {}
    for key, value in params.items():
        m = re.fullmatch(r"searchCriteria\[filter_groups\]\[(\d+)\]\[filters\]\[(\d+)\]\[(\w+)\]", key)
        if m:
            found.setdefault((int(m[1]), int(m[2])), {})[m[3]] = value
    groups: dict[int, list] = {}
    for (g, _f), item in sorted(found.items()):
        groups.setdefault(g, []).append((item["field"], item["value"], item["condition_type"]))
    return [groups[g] for g in sorted(groups)]


def _attribute(node: dict, field: str) -> Any:
    return node.get(field) if field in node else {a["attribute_code"]: a["value"] for a in node["custom_attributes"]}.get(field)


def _holds(node: dict, field: str, value: str, condition: str) -> bool:
    have = _attribute(node, field)
    if condition == "like":
        return value.strip("%").lower() in str(have).lower()
    if condition == "in":
        return str(have) in value.split(",")
    return str(have) == value


class FakeMagento:
    """Pretends to be a Magento store. Records every request."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.catalogue = json.loads(json.dumps(CATALOGUE))
        self.children = json.loads(json.dumps(CHILDREN))
        self.orders = json.loads(json.dumps(ORDERS))
        self.shipments = json.loads(json.dumps(SHIPMENTS))
        self.script: list[httpx2.Response | Exception] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path.split("/rest/V1/", 1)[-1]
        params = dict(request.url.params)
        self.requests.append({"method": request.method, "url": str(request.url), "host_header": request.headers.get("host"), "path": path,
                              "params": params, "headers": dict(request.headers), "sni": request.extensions.get("sni_hostname")})
        if self.script:
            step = self.script.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        if path == "store/storeConfigs":
            return reply(200, [{"base_currency_code": "INR", "secure_base_url": BASE, "secure_base_media_url": MEDIA}])
        if path == "products":
            groups = _groups(params)
            listed = [p for p in self.catalogue if all(any(_holds(p, *f) for f in group) for group in groups)]
            return reply(200, {"items": listed, "total_count": len(listed)})
        if path.startswith("products/"):
            sku = path.split("/", 1)[1]
            found = next((p for p in self.catalogue if p["sku"] == sku), None)
            return reply(200, found) if found else reply(404, {"message": "not found"})
        if path.startswith("configurable-products/") and path.endswith("/children"):
            return reply(200, self.children.get(path.split("/")[1], []))
        if path == "orders":
            groups = _groups(params)
            wanted = groups[0][0][1]
            return reply(200, {"items": [o for o in self.orders.values() if o["increment_id"] == wanted], "total_count": 1})
        if path == "shipments":
            wanted = _groups(params)[0][0][1]
            items = self.shipments.get(wanted, [])
            return reply(200, {"items": items, "total_count": len(items)})
        return reply(404, {"message": "not found"})


def make_client(fake=None, *, creds: StoreCredentials | None = None, resolver=public_resolver, sleep=lambda s: None) -> MagentoClient:
    return MagentoClient(creds or credentials(), http_client=httpx2.Client(transport=httpx2.MockTransport(fake or FakeMagento())), resolver=resolver, sleep=sleep)

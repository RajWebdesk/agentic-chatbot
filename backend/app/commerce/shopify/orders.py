"""Order lookup on Shopify, through the Admin API (Phase 9, tasks 9.6 and 9.7; docs/PHASE9_DESIGN.md).

Field names below follow the Shopify Admin GraphQL API as I understand it. THEY MUST BE CHECKED against the current
documentation and a real development store before this is trusted: that is the live check of step 2 (design note, "verify").

Safety rules kept here:
  * The order number only reaches the search text after it is reduced to letters, digits and hyphens, so a customer cannot
    shape the search. The order that comes back must have EXACTLY that number: a fuzzy search hit is never accepted.
  * Ownership is decided here, by `contact_matches`, against the email or phone ON the order. The contact the customer
    typed is not copied into the result, and an unknown order and a wrong contact both return None.
  * Only the normalized `Order` shape leaves this module: no email, phone, address or name.
"""

import re
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.commerce.adapter import StoreUnavailableError
from app.commerce.contact import contact_matches, normalize_order_number
from app.commerce.models import Order, OrderLine, Shipment

_ORDER_NUMBER = re.compile(r"[A-Za-z0-9\-]{1,20}")

ORDER_QUERY = """
query LookUpOrder($query: String!) {
  orders(first: 3, query: $query) {
    nodes {
      name
      createdAt
      cancelledAt
      displayFulfillmentStatus
      displayFinancialStatus
      email
      phone
      currentTotalPriceSet { shopMoney { amount currencyCode } }
      lineItems(first: 100) { nodes { title variantTitle quantity } }
      fulfillments(first: 10) {
        displayStatus
        estimatedDeliveryAt
        trackingInfo(first: 3) { company number url }
      }
    }
  }
}
"""

_FULFILMENT = {"FULFILLED": "fulfilled", "PARTIALLY_FULFILLED": "partial", "IN_PROGRESS": "partial"}
_PAYMENT = {
    "PAID": "paid",
    "PENDING": "pending",
    "AUTHORIZED": "pending",
    "PARTIALLY_PAID": "pending",
    "PARTIALLY_REFUNDED": "partially_refunded",
    "REFUNDED": "refunded",
    "VOIDED": "voided",
    "EXPIRED": "voided",
}
_SHIPMENT = {
    "IN_TRANSIT": "in_transit",
    "OUT_FOR_DELIVERY": "out_for_delivery",
    "DELIVERED": "delivered",
    "FAILURE": "failed",
    "ATTEMPTED_DELIVERY": "failed",
    "LABEL_PRINTED": "pending",
    "LABEL_PURCHASED": "pending",
    "CONFIRMED": "pending",
    "READY_FOR_PICKUP": "pending",
}


def search_text(order_number: str) -> str | None:
    """The Shopify search text for an order number, or None if the number is not a plausible order number."""
    number = normalize_order_number(order_number)
    return f"name:{number}" if _ORDER_NUMBER.fullmatch(number) else None


def _to_minor(amount: Any) -> int:
    return int((Decimal(str(amount)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _when(value: Any) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def _day(value: Any) -> date | None:
    try:
        return _when(value).date() if value else None
    except ValueError:
        return None


def _shipments(fulfillments: list[dict]) -> list[Shipment]:
    found = []
    for fulfillment in fulfillments or []:
        status = _SHIPMENT.get(str(fulfillment.get("displayStatus") or ""), "unknown")
        estimated = _day(fulfillment.get("estimatedDeliveryAt"))
        trackings = fulfillment.get("trackingInfo") or [{}]
        for tracking in trackings:
            found.append(
                Shipment(
                    carrier=(tracking.get("company") or None),
                    tracking_number=(tracking.get("number") or None),
                    tracking_url=(tracking.get("url") or None),
                    status=status,
                    estimated_delivery=estimated,
                )
            )
    return found


def map_order(node: dict[str, Any], *, with_shipments: bool) -> Order:
    money = (node.get("currentTotalPriceSet") or {}).get("shopMoney") or {}
    if not money.get("currencyCode") or money.get("amount") in (None, "") or not node.get("createdAt"):
        raise StoreUnavailableError("The store returned an unreadable order.")  # never a made-up total of zero
    return Order(
        number=normalize_order_number(str(node["name"])),
        placed_at=_when(node["createdAt"]),
        cancelled=bool(node.get("cancelledAt")),
        fulfilment=_FULFILMENT.get(str(node.get("displayFulfillmentStatus") or ""), "unfulfilled"),
        payment=_PAYMENT.get(str(node.get("displayFinancialStatus") or ""), "unknown"),
        currency=str(money["currencyCode"]),
        total_minor=_to_minor(money["amount"]),
        lines=[
            OrderLine(title=str(line.get("title") or "Item"), variant_title=(line.get("variantTitle") or None), quantity=max(1, int(line.get("quantity") or 1)))
            for line in ((node.get("lineItems") or {}).get("nodes") or [])
        ],
        shipments=_shipments(node.get("fulfillments") or []) if with_shipments else [],
    )


def pick_exact_order(nodes: list[dict[str, Any]], order_number: str) -> dict[str, Any] | None:
    """The node with EXACTLY this order number (no contact check: used only after ownership was proved)."""
    wanted = normalize_order_number(order_number).casefold()
    for node in nodes:
        if normalize_order_number(str(node.get("name") or "")).casefold() == wanted:
            return node
    return None


def pick_owned_order(nodes: list[dict[str, Any]], order_number: str, contact: str) -> dict[str, Any] | None:
    """The one node that has EXACTLY this order number AND whose email or phone is `contact`; otherwise None."""
    wanted = normalize_order_number(order_number).casefold()
    for node in nodes:
        if normalize_order_number(str(node.get("name") or "")).casefold() != wanted:
            continue
        if contact_matches(contact, node.get("email"), node.get("phone")):
            return node
    return None

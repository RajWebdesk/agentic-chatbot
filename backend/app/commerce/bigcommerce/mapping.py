"""Turning BigCommerce's data into our common shapes (Phase 9, task 9.3).

Plain functions, no network. Everything from the store (names, descriptions, option labels) is untrusted text: cleaned of control
characters and cut short, and only ever passed on as data. The field names follow BigCommerce's Catalog v3, Orders v2 and Carts
v3 documentation as understood on 2026-12-11 and are marked to be VERIFIED against a real sandbox store.

Ids: a product is its BigCommerce product id ("113"). A variant is "<product id>:<variant id>" ("113:77") because a cart line
needs both and our cart change names only one id.
"""

import html
import logging
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

from app.commerce.contact import normalize_order_number
from app.commerce.models import (
    Cart,
    CartLine,
    Order,
    OrderLine,
    Product,
    ProductSummary,
    SearchCriteria,
    Shipment,
    Variant,
    format_price_range,
)
from app.commerce.shopify.mapping import (  # generic helpers, shared on purpose: one definition of "money" and "safe text"
    LOW_STOCK_THRESHOLD,
    MAX_DESCRIPTION_CHARS,
    MAX_VARIANTS,
    SHORT_DESCRIPTION_CHARS,
    clean_text,
    money_to_minor,
)

logger = logging.getLogger(__name__)

PRODUCT_ID = re.compile(r"\d{1,12}")
VARIANT_ID = re.compile(r"\d{1,12}:\d{1,12}")
CART_ID = re.compile(r"[0-9a-fA-F-]{36}")
ORDER_ID = re.compile(r"\d{1,12}")
_TAGS = re.compile(r"<[^>]*>")
_CURRENCY = re.compile(r"[A-Z]{3}")


def plain_text(value: Any, limit: int) -> str:
    """Store descriptions are HTML: tags removed, entities decoded, spaces tidied."""
    if not isinstance(value, str):
        return ""
    text = html.unescape(_TAGS.sub(" ", value))
    return clean_text(re.sub(r"\s+", " ", text), limit)


def _price(value: Any) -> int | None:
    return money_to_minor(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def product_url(secure_url: str, node: dict[str, Any]) -> str | None:
    path = (node.get("custom_url") or {}).get("url") if isinstance(node.get("custom_url"), dict) else None
    if not isinstance(path, str) or not path.startswith("/") or "//" in path or ".." in path or not secure_url.startswith("https://"):
        return None
    return secure_url.rstrip("/") + clean_text(path, 300).replace(" ", "%20")


def _image(node: dict[str, Any]) -> str | None:
    primary = node.get("primary_image")
    url = primary.get("url_standard") if isinstance(primary, dict) else None
    return url if isinstance(url, str) and url.startswith("https://") else None


def _purchasable(product: dict[str, Any], variant: dict[str, Any] | None) -> tuple[bool, int | None]:
    """(can it be bought right now, units left when the store counts them)."""
    if product.get("availability") == "disabled" or (variant or {}).get("purchasing_disabled"):
        return False, None
    tracking = product.get("inventory_tracking")
    if tracking == "variant" and variant is not None:
        level = _int(variant.get("inventory_level"))
    elif tracking == "product":
        level = _int(product.get("inventory_level"))
    else:
        return True, None  # the store does not count stock for this product
    return (level is None or level > 0), level


def to_variant(product: dict[str, Any], node: Any, *, expose_quantities: bool) -> tuple[Variant, str] | None:
    if not isinstance(node, dict) or _int(node.get("id")) is None or _int(product.get("id")) is None:
        return None
    price = _price(node.get("calculated_price"))
    if price is None:
        price = _price(node.get("price"))
    if price is None:
        price = _price(product.get("calculated_price"))
    if price is None:
        return None
    options: dict[str, str] = {}
    for option in node.get("option_values") or []:
        if isinstance(option, dict):
            name, value = clean_text(option.get("option_display_name"), 40).lower(), clean_text(option.get("label"), 60)
            if name and value:
                options["color" if name == "colour" else name] = value
    available, level = _purchasable(product, node)
    return (
        Variant(
            id=f"{product['id']}:{node['id']}",
            title=" / ".join(options.values()) or "Default",
            options=options,
            price_minor=price,
            in_stock=available,
            low_stock=available and level is not None and 0 < level <= LOW_STOCK_THRESHOLD,
            quantity=level if (expose_quantities and level is not None) else None,
        ),
        "",
    )


def to_product(node: Any, secure_url: str, currency: str, *, expose_quantities: bool) -> Product | None:
    if not isinstance(node, dict) or _int(node.get("id")) is None or node.get("is_visible") is False:
        return None
    url, title = product_url(secure_url, node), clean_text(node.get("name"))
    raw = [v for v in (node.get("variants") or [])[:MAX_VARIANTS]]
    pairs = [p for p in (to_variant(node, v, expose_quantities=expose_quantities) for v in raw) if p is not None]
    if url is None or not title or not pairs:
        return None
    return Product(
        id=str(node["id"]), title=title, description=plain_text(node.get("description"), MAX_DESCRIPTION_CHARS), category="other",
        url=url, image_url=_image(node), currency=currency, variants=[v for v, _ in pairs],
        variants_truncated=len(node.get("variants") or []) > MAX_VARIANTS,
    )


def to_summary(node: Any, secure_url: str, currency: str) -> ProductSummary | None:
    product = to_product(node, secure_url, currency, expose_quantities=False)
    if product is None:
        return None
    return ProductSummary(
        id=product.id, title=product.title, category=product.category,
        short_description=plain_text(node.get("description"), SHORT_DESCRIPTION_CHARS), currency=currency,
        price_from_minor=product.price_from_minor, price_to_minor=product.price_to_minor, price_display=product.price_display,
        in_stock=product.in_stock, url=product.url, image_url=product.image_url,
    )


def passes_filters(summary: ProductSummary, criteria: SearchCriteria) -> bool:
    """A second check on every result: a filter the store applied loosely is still honoured."""
    if criteria.max_price_minor is not None and summary.price_from_minor > criteria.max_price_minor:
        return False
    if criteria.min_price_minor is not None and summary.price_to_minor < criteria.min_price_minor:
        return False
    return not (criteria.in_stock_only and not summary.in_stock)


# ---------------------------------------------------------------- orders (V2)

# BigCommerce's fixed order status ids (verify against the store's own list).
_FULFILLED = {2, 10}  # Shipped, Completed
_PARTIAL = {3}  # Partially Shipped
_CANCELLED = {5}  # Cancelled
_PAYMENT = {"captured": "paid", "paid": "paid", "authorized": "paid", "pending": "pending", "capture pending": "pending",
            "partially refunded": "partially_refunded", "refunded": "refunded", "void": "voided", "voided": "voided", "declined": "voided"}


def _placed_at(value: Any) -> datetime:
    try:
        moment = parsedate_to_datetime(value) if isinstance(value, str) else None
    except (TypeError, ValueError):
        moment = None
    if moment is None:
        raise ValueError("unreadable order date")
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _payment(order: dict[str, Any]) -> str:
    status_id = _int(order.get("status_id"))
    if status_id == 4:
        return "refunded"
    if status_id == 14:
        return "partially_refunded"
    return _PAYMENT.get(str(order.get("payment_status") or "").strip().lower(), "unknown")


def _fulfilment(order: dict[str, Any], status_id: int | None) -> str:
    """By status, and otherwise by what was actually sent: a refunded order may well have been shipped."""
    if status_id in _FULFILLED:
        return "fulfilled"
    if status_id in _PARTIAL:
        return "partial"
    shipped, total = _int(order.get("items_shipped")) or 0, _int(order.get("items_total")) or 0
    if shipped > 0:
        return "fulfilled" if shipped >= total > 0 else "partial"
    return "unfulfilled"


def map_shipments(raw: Any) -> list[Shipment]:
    shipments = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        number = clean_text(item.get("tracking_number"), 80) or None
        link = item.get("tracking_link")
        shipments.append(
            Shipment(
                carrier=clean_text(item.get("shipping_provider") or item.get("shipping_method"), 80) or None,
                tracking_number=number, tracking_url=link if isinstance(link, str) else None,
                status="unknown",  # BigCommerce does not report carrier progress: never guessed
            )
        )
    return shipments[:10]


def map_order(order: Any, products: Any, shipments: Any) -> Order:
    """Raises ValueError when the order cannot be read: an unreadable order is an error, never a shorter one."""
    if not isinstance(order, dict) or _int(order.get("id")) is None:
        raise ValueError("unreadable order")
    total, currency = _price(order.get("total_inc_tax")), order.get("currency_code")
    if total is None or not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        raise ValueError("unreadable order total")
    status_id = _int(order.get("status_id"))
    lines = []
    for item in products if isinstance(products, list) else []:
        quantity = _int(item.get("quantity")) if isinstance(item, dict) else None
        title = clean_text(item.get("name"), 200) if isinstance(item, dict) else ""
        if quantity and quantity >= 1 and title:
            lines.append(OrderLine(title=title, quantity=quantity))
    return Order(
        number=str(order["id"]), placed_at=_placed_at(order.get("date_created")), cancelled=status_id in _CANCELLED,
        fulfilment=_fulfilment(order, status_id),
        payment=_payment(order), currency=currency, total_minor=total, lines=lines, shipments=map_shipments(shipments),
    )


def order_id_for(order_number: str) -> str | None:
    """BigCommerce's order number IS the order id: digits only (a leading # is fine)."""
    number = normalize_order_number(order_number)
    return number if ORDER_ID.fullmatch(number) else None


# ---------------------------------------------------------------- carts (v3)


def map_cart(data: Any, checkout_url: str | None) -> Cart:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ValueError("unreadable cart")
    currency = (data.get("currency") or {}).get("code") if isinstance(data.get("currency"), dict) else None
    if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        raise ValueError("unreadable cart currency")
    items = data.get("line_items") or {}
    lines: list[CartLine] = []
    for group in ("physical_items", "digital_items"):
        for item in (items.get(group) or []) if isinstance(items, dict) else []:
            price = _price((item or {}).get("sale_price") if (item or {}).get("sale_price") is not None else (item or {}).get("list_price"))
            quantity, product_id, variant_id = _int(item.get("quantity")), _int(item.get("product_id")), _int(item.get("variant_id"))
            name = clean_text(item.get("name"), 200)
            if price is None or not quantity or quantity < 1 or product_id is None or variant_id is None or not name or not isinstance(item.get("id"), str):
                raise ValueError("unreadable cart line")
            lines.append(
                CartLine(line_id=item["id"], variant_id=f"{product_id}:{variant_id}", product_title=name, variant_title=None,
                         quantity=quantity, unit_price_minor=price)
            )
    return Cart(id=data["id"], currency=currency, lines=lines, checkout_url=checkout_url if lines else None)

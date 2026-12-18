"""Turning Magento's REST data into our common shapes (Phase 9, task 9.2).

Plain functions, no network. Everything from the store is untrusted text: cleaned and cut short, passed on only as data. Field names
follow the Magento 2 REST documentation (products, orders, shipments, storeConfigs) as understood on 2026-12-12 and are marked to
be VERIFIED against a real instance.

Ids: a product is its SKU (checked: letters, digits, dot, underscore, hyphen). The variant of a simple product is its own SKU; a
configurable product's variants are its child products' SKUs. Option names and values of a configurable product are NOT mapped
(Magento hands out numeric option codes that need extra calls to translate): the child's own name is the variant title.
"""

import html
import logging
import re
from datetime import datetime, timezone
from typing import Any

from app.commerce.contact import normalize_order_number
from app.commerce.models import Order, OrderLine, Product, ProductSummary, SearchCriteria, Shipment, Variant
from app.commerce.shopify.mapping import (
    LOW_STOCK_THRESHOLD,
    MAX_DESCRIPTION_CHARS,
    MAX_VARIANTS,
    SHORT_DESCRIPTION_CHARS,
    clean_text,
    money_to_minor,
)

logger = logging.getLogger(__name__)

SKU = re.compile(r"[A-Za-z0-9._-]{1,64}")
ORDER_NUMBER = re.compile(r"[A-Za-z0-9-]{1,32}")
_TAGS = re.compile(r"<[^>]*>")
_CURRENCY = re.compile(r"[A-Z]{3}")
_VISIBLE = {2, 3, 4}  # catalogue, search, both: 1 means "not visible individually" (a child of a configurable product)


def plain_text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return clean_text(re.sub(r"\s+", " ", html.unescape(_TAGS.sub(" ", value))), limit)


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _money(value: Any) -> int | None:
    return money_to_minor(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None


def _number(value: Any) -> float | None:
    try:
        return float(value) if isinstance(value, (int, float, str)) and not isinstance(value, bool) else None
    except ValueError:
        return None


def _attributes(node: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for item in node.get("custom_attributes") or []:
        if isinstance(item, dict) and isinstance(item.get("attribute_code"), str):
            found[item["attribute_code"]] = item.get("value")
    return found


def _moment(value: Any) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc) if isinstance(value, str) else None
    except ValueError:
        return None


def effective_price(node: dict[str, Any], now: datetime) -> int | None:
    """What the store charges now: the normal price, or the special price while its dates (if any) allow it."""
    price = _money(node.get("price"))
    if price is None:
        return None
    attrs = _attributes(node)
    special = _money(attrs.get("special_price")) if attrs.get("special_price") not in (None, "") else None
    if special is not None and special < price:
        start, end = _moment(attrs.get("special_from_date")), _moment(attrs.get("special_to_date"))
        if (start is None or start <= now) and (end is None or now <= end):
            return special
    return price


def _stock(node: dict[str, Any]) -> tuple[bool, int | None] | None:
    """(can it be bought, units left when the store counts them), or None when the store does not say (never guessed)."""
    item = (node.get("extension_attributes") or {}).get("stock_item") if isinstance(node.get("extension_attributes"), dict) else None
    if not isinstance(item, dict) or not isinstance(item.get("is_in_stock"), bool):
        return None
    quantity = item.get("qty") if isinstance(item.get("qty"), (int, float)) and not isinstance(item.get("qty"), bool) else None
    counted = item.get("manage_stock") is not False and quantity is not None
    level = int(quantity) if counted else None
    return (item["is_in_stock"] and (level is None or level > 0)), level


def to_variant(node: Any, *, title: str | None, now: datetime, expose_quantities: bool) -> Variant | None:
    if not isinstance(node, dict) or not isinstance(node.get("sku"), str) or not SKU.fullmatch(node["sku"]) or node.get("status") == 2:
        return None
    price, stock = effective_price(node, now), _stock(node)
    if price is None or stock is None:
        return None
    available, level = stock
    return Variant(
        id=node["sku"], title=title or clean_text(node.get("name"), 120) or "Default", options={}, price_minor=price, in_stock=available,
        low_stock=available and level is not None and level <= LOW_STOCK_THRESHOLD, quantity=level if (expose_quantities and level is not None) else None,
    )


def is_listed(node: Any) -> bool:
    return isinstance(node, dict) and node.get("status") == 1 and _int(node.get("visibility")) in _VISIBLE


def product_url(base: str, node: dict[str, Any]) -> str | None:
    number = _int(node.get("id"))
    return f"{base.rstrip('/')}/catalog/product/view/id/{number}" if number and base.startswith("https://") else None


def image_url(media_base: str, node: dict[str, Any]) -> str | None:
    for entry in node.get("media_gallery_entries") or []:
        path = entry.get("file") if isinstance(entry, dict) and not entry.get("disabled") else None
        if isinstance(path, str) and path.startswith("/") and ".." not in path and "//" not in path and media_base.startswith("https://"):
            return f"{media_base.rstrip('/')}/catalog/product{clean_text(path, 200).replace(' ', '%20')}"
    return None


def to_product(
    node: Any, children: list[Any], store: "StoreInfo", *, now: datetime, expose_quantities: bool
) -> Product | None:
    """`children`: the child products of a configurable product (empty for a simple one)."""
    if not is_listed(node) or not isinstance(node.get("sku"), str) or not SKU.fullmatch(node["sku"]):
        return None
    configurable = node.get("type_id") == "configurable"
    sources = children if configurable else [node]
    raw = [c for c in sources[:MAX_VARIANTS]]
    variants = [v for v in (to_variant(c, title=None if configurable else "Default", now=now, expose_quantities=expose_quantities) for c in raw) if v]
    url, title = product_url(store.base_url, node), clean_text(node.get("name"))
    if url is None or not title or not variants:
        return None
    return Product(
        id=node["sku"], title=title, description=plain_text(_attributes(node).get("description"), MAX_DESCRIPTION_CHARS), category="other",
        url=url, image_url=image_url(store.media_url, node), currency=store.currency, variants=variants,
        variants_truncated=len(sources) > MAX_VARIANTS,
    )


def to_summary(product: Product, node: dict[str, Any]) -> ProductSummary:
    attrs = _attributes(node)
    return ProductSummary(
        id=product.id, title=product.title, category=product.category,
        short_description=plain_text(attrs.get("short_description") or attrs.get("description"), SHORT_DESCRIPTION_CHARS), currency=product.currency,
        price_from_minor=product.price_from_minor, price_to_minor=product.price_to_minor, price_display=product.price_display,
        in_stock=product.in_stock, url=product.url, image_url=product.image_url,
    )


def passes_filters(summary: ProductSummary, criteria: SearchCriteria) -> bool:
    """Price limits are applied HERE, on every result (a configurable product has no usable price of its own in the store's search)."""
    if criteria.max_price_minor is not None and summary.price_from_minor > criteria.max_price_minor:
        return False
    if criteria.min_price_minor is not None and summary.price_to_minor < criteria.min_price_minor:
        return False
    return not (criteria.in_stock_only and not summary.in_stock)


class StoreInfo:
    """The store's currency and public addresses, learned once from `store/storeConfigs`."""

    def __init__(self, currency: str, base_url: str, media_url: str) -> None:
        self.currency, self.base_url, self.media_url = currency, base_url, media_url


def map_store(data: Any) -> StoreInfo:
    config = data[0] if isinstance(data, list) and data and isinstance(data[0], dict) else None
    if config is None:
        raise ValueError("unreadable store details")
    currency, base, media = config.get("base_currency_code"), config.get("secure_base_url"), config.get("secure_base_media_url")
    if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency) or not isinstance(base, str) or not base.startswith("https://"):
        raise ValueError("unreadable store details")
    return StoreInfo(currency, base, media if isinstance(media, str) and media.startswith("https://") else "")


# ---------------------------------------------------------------- orders


def order_number_for(value: str) -> str | None:
    number = normalize_order_number(value)
    return number if ORDER_NUMBER.fullmatch(number) else None


def _quantity(value: Any) -> float:
    number = _number(value)
    return number if number is not None and number >= 0 else 0.0


def _fulfilment(items: list[dict[str, Any]], status: Any) -> str:
    wanted = [(i, _quantity(i.get("qty_ordered")) - _quantity(i.get("qty_canceled"))) for i in items]
    wanted = [(i, w) for i, w in wanted if w > 0]
    if status == "complete":
        return "fulfilled"
    if not wanted:
        return "unfulfilled"
    shipped = [min(_quantity(i.get("qty_shipped")), w) for i, w in wanted]
    if all(s >= w for s, (_, w) in zip(shipped, wanted)):
        return "fulfilled"
    return "partial" if any(s > 0 for s in shipped) else "unfulfilled"


def _payment(order: dict[str, Any], total: int, cancelled: bool) -> str:
    paid, refunded = _money(order.get("total_paid") or 0), _money(order.get("total_refunded") or 0)
    if paid is None or refunded is None:
        return "unknown"
    if total > 0 and refunded >= total:
        return "refunded"
    if refunded > 0:
        return "partially_refunded"
    if paid >= total and paid > 0:
        return "paid"
    if cancelled:
        return "voided"
    return "pending" if paid == 0 else "unknown"


def map_shipments(raw: Any) -> list[Shipment]:
    shipments: list[Shipment] = []
    for item in (raw.get("items") if isinstance(raw, dict) else None) or []:
        tracks = [t for t in (item.get("tracks") or []) if isinstance(t, dict)] if isinstance(item, dict) else []
        for track in tracks or [{}]:
            shipments.append(
                Shipment(
                    carrier=clean_text(track.get("title") or track.get("carrier_code"), 80) or None,
                    tracking_number=clean_text(track.get("track_number"), 80) or None,
                    tracking_url=None,  # Magento stores no tracking link; the number is given as it is
                    status="unknown",  # Magento does not report carrier progress: never guessed
                )
            )
    return shipments[:10]


def map_order(order: Any, shipments: Any) -> Order:
    """Raises ValueError when the order cannot be read: an unreadable order is an error, never a shorter one."""
    if not isinstance(order, dict) or not isinstance(order.get("increment_id"), str):
        raise ValueError("unreadable order")
    total, currency, placed = _money(order.get("grand_total")), order.get("order_currency_code"), _moment(order.get("created_at"))
    if total is None or not isinstance(currency, str) or not _CURRENCY.fullmatch(currency) or placed is None:
        raise ValueError("unreadable order")
    top = [i for i in (order.get("items") or []) if isinstance(i, dict) and i.get("parent_item_id") is None]  # a configurable's child repeats it
    lines = []
    for item in top:
        quantity, title = _quantity(item.get("qty_ordered")), clean_text(item.get("name"), 200)
        if quantity >= 1 and title:
            lines.append(OrderLine(title=title, quantity=int(quantity)))
    cancelled = order.get("status") == "canceled" or order.get("state") == "canceled"
    return Order(
        number=order["increment_id"], placed_at=placed, cancelled=cancelled, fulfilment=_fulfilment(top, order.get("status")),
        payment=_payment(order, total, cancelled), currency=currency, total_minor=total, lines=lines, shipments=map_shipments(shipments),
    )

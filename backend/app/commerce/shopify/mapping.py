"""Turning Shopify's data into our common store shapes, and our search into Shopify's syntax.

Everything here is a plain function with no network access, so it is easy to test.
Anything that comes from the shop (titles, descriptions, option names) is UNTRUSTED text:
it is cleaned of control characters and cut to a sensible length, and it is only ever passed
on as data, never treated as instructions.
"""

import logging
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from app.commerce.models import (
    Product,
    ProductSummary,
    SearchCriteria,
    Variant,
    format_price_range,
)

logger = logging.getLogger(__name__)

PRODUCT_GID = re.compile(r"^gid://shopify/Product/\d{1,20}$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WORD = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*", re.UNICODE)

LOW_STOCK_THRESHOLD = 3
MAX_AMOUNT = Decimal(1_000_000_000)
SHORT_DESCRIPTION_CHARS = 120
MAX_DESCRIPTION_CHARS = 1500
MAX_TEXT_CHARS = 200
MAX_VARIANTS = 100
MAX_SEARCH_WORDS = 8
MAX_WORD_CHARS = 40

# Words that are search operators in Shopify's syntax, or carry no meaning for a search.
_OPERATORS = frozenset({"and", "or", "not"})
_STOPWORDS = frozenset(
    "a an the for in under below above over me show do you have any with of to on some find looking "
    "want need i my is are this that it please can could get give rupees rupee rs inr use used "
    "size sizes color colour colors colours".split()
)


def clean_text(value: Any, limit: int = MAX_TEXT_CHARS) -> str:
    """Shop text made safe to pass on: control characters removed, length limited."""
    if not isinstance(value, str):
        return ""
    text = _CONTROL.sub("", value).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def money_to_minor(amount: Any) -> int | None:
    """'1799.00' -> 179900 (paise). None if it is not a valid non-negative amount."""
    try:
        value = Decimal(str(amount))
        # A billion currency units is far beyond any real price; refusing larger values also
        # stops absurd exponents such as "1e999999" from overflowing the arithmetic below.
        if not value.is_finite() or value < 0 or value > MAX_AMOUNT:
            return None
        return int((value * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except (ArithmeticError, ValueError):  # includes InvalidOperation and Overflow
        return None


def _money(node: Any) -> tuple[int, str] | None:
    if not isinstance(node, dict):
        return None
    minor = money_to_minor(node.get("amount"))
    currency = node.get("currencyCode")
    if minor is None or not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
        return None
    return minor, currency


def product_url(domain: str, handle: Any) -> str | None:
    if not isinstance(handle, str) or not handle.strip():
        return None
    return f"https://{domain}/products/{quote(handle.strip(), safe='-_')}"


def _image_url(node: Any) -> str | None:
    url = (node or {}).get("url") if isinstance(node, dict) else None
    return url if isinstance(url, str) and url.startswith("https://") else None


def _option_key(name: str) -> str:
    key = clean_text(name, 40).lower()
    return "color" if key == "colour" else key


def to_variant(node: Any, *, expose_quantities: bool) -> tuple[Variant, str] | None:
    """One Shopify variant -> (our Variant, its currency). None if it cannot be understood."""
    if not isinstance(node, dict) or not isinstance(node.get("id"), str):
        return None
    price = _money(node.get("price"))
    if price is None:
        return None
    options: dict[str, str] = {}
    for selected in node.get("selectedOptions") or []:
        if not isinstance(selected, dict):
            continue
        name, value = clean_text(selected.get("name"), 40), clean_text(selected.get("value"), 60)
        if not name or not value:
            continue
        if name.lower() == "title" and value.lower() == "default title":
            continue  # Shopify's placeholder for products without real options
        options[_option_key(name)] = value
    quantity = node.get("quantityAvailable")
    quantity = quantity if isinstance(quantity, int) and not isinstance(quantity, bool) else None
    available = bool(node.get("availableForSale"))
    title = " / ".join(options.values()) or "Default"
    return (
        Variant(
            id=node["id"],
            title=title,
            options=options,
            price_minor=price[0],
            in_stock=available,
            low_stock=available and quantity is not None and 0 < quantity <= LOW_STOCK_THRESHOLD,
            quantity=quantity if (expose_quantities and quantity is not None) else None,
        ),
        price[1],
    )


def _price_range(node: Any) -> tuple[int, int, str] | None:
    low = _money((node or {}).get("minVariantPrice")) if isinstance(node, dict) else None
    high = _money((node or {}).get("maxVariantPrice")) if isinstance(node, dict) else None
    if low is None or high is None or low[1] != high[1]:
        return None
    return low[0], max(low[0], high[0]), low[1]


def to_summary(node: Any, domain: str) -> ProductSummary | None:
    if not isinstance(node, dict) or not isinstance(node.get("id"), str):
        return None
    prices = _price_range(node.get("priceRange"))
    url = product_url(domain, node.get("handle"))
    title = clean_text(node.get("title"))
    if prices is None or url is None or not title:
        return None
    low, high, currency = prices
    return ProductSummary(
        id=node["id"],
        title=title,
        category=clean_text(node.get("productType"), 60) or "other",
        short_description=clean_text(node.get("description"), SHORT_DESCRIPTION_CHARS),
        currency=currency,
        price_from_minor=low,
        price_to_minor=high,
        price_display=format_price_range(low, high, currency),
        in_stock=bool(node.get("availableForSale")),
        url=url,
        image_url=_image_url(node.get("featuredImage")),
    )


def to_product(node: Any, domain: str, *, expose_quantities: bool) -> Product | None:
    if not isinstance(node, dict) or not isinstance(node.get("id"), str):
        return None
    url = product_url(domain, node.get("handle"))
    title = clean_text(node.get("title"))
    connection = node.get("variants") or {}
    raw_variants = connection.get("nodes") if isinstance(connection, dict) else None
    converted = [to_variant(v, expose_quantities=expose_quantities) for v in (raw_variants or [])[:MAX_VARIANTS]]
    pairs = [pair for pair in converted if pair is not None]
    if url is None or not title or not pairs:
        return None
    currencies = {currency for _, currency in pairs}
    if len(currencies) != 1:
        logger.warning("Product has variants in several currencies; skipped")
        return None
    truncated = bool(isinstance(connection, dict) and (connection.get("pageInfo") or {}).get("hasNextPage"))
    price_range = _price_range(node.get("priceRange")) if truncated else None
    if truncated:
        logger.warning("Product has more than %d variants; the list is cut off", MAX_VARIANTS)
    return Product(
        id=node["id"],
        title=title,
        description=clean_text(node.get("description"), MAX_DESCRIPTION_CHARS),
        category=clean_text(node.get("productType"), 60) or "other",
        url=url,
        image_url=_image_url(node.get("featuredImage")),
        currency=next(iter(currencies)),
        variants=[variant for variant, _ in pairs],
        variants_truncated=truncated,
        price_range_minor=(price_range[0], price_range[1]) if price_range else None,
    )


# --- pictures (app/pictures/) ---

MAX_PICTURES_PER_PRODUCT = 10


@dataclass(frozen=True)
class StorePicture:
    product_id: str
    title: str
    image_url: str
    design: str | None  # which design it shows ("Ice", "Red"), when the product has more than one picture


@dataclass(frozen=True)
class PictureListing:
    pictures: list[StorePicture]
    product_ids: frozenset[str]  # every product read, with or without a picture
    complete: bool


def product_pictures(node: Any) -> list[StorePicture] | None:
    """One product's distinct pictures: each design's own, the main one, then the rest of its gallery. None if the node
    cannot be understood."""
    if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not PRODUCT_GID.fullmatch(node["id"]):
        return None
    title = clean_text(node.get("title"))
    if not title:
        return None
    by_url: dict[str, list[dict[str, str]]] = {}
    every: list[dict[str, str]] = []
    for variant in (node.get("variants") or {}).get("nodes") or []:
        if not isinstance(variant, dict):
            continue
        options = {
            clean_text(o.get("name"), 40): clean_text(o.get("value"), 60)
            for o in variant.get("selectedOptions") or [] if isinstance(o, dict)
        }
        options = {k: v for k, v in options.items() if k and v and v.lower() != "default title"}
        every.append(options)
        url = _image_url(variant.get("image"))
        if url:
            by_url.setdefault(url, []).append(options)
    gallery = [node.get("featuredImage"), *((node.get("images") or {}).get("nodes") or [])]
    for image in gallery:
        url = _image_url(image)
        if url:
            by_url.setdefault(url, [])
    # A product showing one picture for everything has no design to name.
    varying = {name for name in {k for o in every for k in o} if len({o.get(name) for o in every}) > 1}
    found: list[StorePicture] = []
    for url, shown in by_url.items():
        design = None
        if len(by_url) > 1 and shown:
            values = []
            for name in shown[0]:
                if name in varying and len({o.get(name) for o in shown}) == 1:
                    values.append(shown[0][name])
            design = " / ".join(values)[:200] or None
        if len(url) <= 1000:
            found.append(StorePicture(node["id"], title, url, design))
    return found[:MAX_PICTURES_PER_PRODUCT]


# --- building Shopify's search text from our search request ---


def search_words(
    query: str | None, category: str | None = None, *, drop_numbers: bool = False, price_numbers: set[str] | None = None
) -> list[str]:
    """Plain keywords for the search, with every special character, operator and filler word
    removed, so a customer's (or the AI's) text can never change the meaning of the query.

    `drop_numbers` removes bare numbers. It is used when a price filter is given, because a
    leftover "2000" from "under 2000 rupees" would otherwise be required as a search word and
    match nothing. With `price_numbers`, only those numbers are removed: the 15 of "iphone 15" stays."""
    words: list[str] = []
    for source in (query or "", category or ""):
        for word in _WORD.findall(re.sub(r"(?<=\d),(?=\d)", "", source.lower())):
            word = word[:MAX_WORD_CHARS]
            if word in _OPERATORS or word in _STOPWORDS or word in words:
                continue
            if drop_numbers and word.isdigit() and (price_numbers is None or word in price_numbers):
                continue
            words.append(word)
    return words[:MAX_SEARCH_WORDS]


def _decimal_text(minor: int) -> str:
    amount = (Decimal(minor) / 100).normalize()
    return format(amount, "f")


def build_search_text(criteria: SearchCriteria, words: list[str], *, any_word: bool) -> str:
    """Shopify search text. Every word is required, or (any_word=True) any one of them."""
    parts: list[str] = []
    if words:
        parts.append("(" + " OR ".join(words) + ")" if any_word and len(words) > 1 else " ".join(words))
    if criteria.in_stock_only:
        parts.append("available_for_sale:true")
    if criteria.max_price_minor is not None:
        parts.append(f"variants.price:<={_decimal_text(criteria.max_price_minor)}")
    if criteria.min_price_minor is not None:
        parts.append(f"variants.price:>={_decimal_text(criteria.min_price_minor)}")
    return " ".join(parts)


def passes_filters(summary: ProductSummary, criteria: SearchCriteria) -> bool:
    """A second check on every result, so a filter Shopify applied loosely is still honoured."""
    if criteria.max_price_minor is not None and summary.price_from_minor > criteria.max_price_minor:
        return False
    if criteria.min_price_minor is not None and summary.price_to_minor < criteria.min_price_minor:
        return False
    if criteria.in_stock_only and not summary.in_stock:
        return False
    return True

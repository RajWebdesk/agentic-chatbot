"""The common (normalized) shapes for store data.

Every store platform (mock now, Shopify in Phase 4, Magento and BigCommerce in Phase 9)
must translate its own data into these shapes, so the agent never needs to know which
platform a project uses.

Money is stored as whole minor units (paise for INR) in integers: floats are unsafe for
money. The `*_display` fields give the AI a ready, correctly formatted price to quote.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field

CURRENCY_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


def format_money(amount_minor: int, currency: str) -> str:
    """Format an amount for display, e.g. 179900 INR -> '₹1,799'.

    INR uses Indian digit grouping (1,00,000). Whole amounts show no decimals.
    """
    sign = "-" if amount_minor < 0 else ""
    major, minor = divmod(abs(amount_minor), 100)
    digits = str(major)
    if currency == "INR" and len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        digits = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head) + "," + tail
    elif currency != "INR":
        digits = f"{major:,}"
    symbol = CURRENCY_SYMBOLS.get(currency, f"{currency} ")
    decimals = f".{minor:02d}" if minor else ""
    return f"{sign}{symbol}{digits}{decimals}"


def format_price_range(low_minor: int, high_minor: int, currency: str) -> str:
    if low_minor == high_minor:
        return format_money(low_minor, currency)
    return f"{format_money(low_minor, currency)} - {format_money(high_minor, currency)}"


class Variant(BaseModel):
    """One purchasable version of a product, such as 'Black / size 9'."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    options: dict[str, str]  # e.g. {"color": "Black", "size": "9"}
    price_minor: int = Field(ge=0)  # 0 is allowed: free items exist
    in_stock: bool
    low_stock: bool = False  # in stock, but only a few left
    # Exact count. None unless the store allows showing exact stock ("where permitted").
    quantity: int | None = None


class Product(BaseModel):
    """Full product details."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    description: str
    category: str
    url: str
    image_url: str | None = None
    currency: str
    variants: list[Variant]
    # True when the store has more variants than were fetched (the list is cut off).
    variants_truncated: bool = False
    # The store's own price range, used instead of the listed variants when the list is cut
    # off. Not shown to the AI (it sees price_from_minor / price_to_minor / price_display).
    price_range_minor: tuple[int, int] | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def price_from_minor(self) -> int:
        if self.price_range_minor is not None:
            return self.price_range_minor[0]
        return min(v.price_minor for v in self.variants)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def price_to_minor(self) -> int:
        if self.price_range_minor is not None:
            return self.price_range_minor[1]
        return max(v.price_minor for v in self.variants)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def price_display(self) -> str:
        return format_price_range(self.price_from_minor, self.price_to_minor, self.currency)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def in_stock(self) -> bool:
        return any(v.in_stock for v in self.variants)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def available_options(self) -> dict[str, list[str]]:
        """Every value that exists for each option, e.g. {"size": ["S", "M", "L"]}."""
        return collect_options(self.variants)


class ProductSummary(BaseModel):
    """A short product entry for search results."""

    model_config = ConfigDict(frozen=True)

    id: str
    title: str
    category: str
    short_description: str
    currency: str
    price_from_minor: int
    price_to_minor: int
    price_display: str
    in_stock: bool
    url: str
    image_url: str | None = None


class SearchCriteria(BaseModel):
    """What to look for. Prices are in minor units (paise)."""

    model_config = ConfigDict(frozen=True)

    query: str | None = None
    category: str | None = None
    min_price_minor: int | None = Field(default=None, ge=0)
    max_price_minor: int | None = Field(default=None, ge=0)
    in_stock_only: bool = False
    limit: int = Field(default=5, ge=1, le=10)
    # "relevance" = best match first; "price_asc" = cheapest first; "price_desc" = dearest first.
    sort: Literal["relevance", "price_asc", "price_desc"] = "relevance"


class SearchResult(BaseModel):
    products: list[ProductSummary]
    total_matches: int  # how many matched in all (may be more than were returned)
    # False when no product matched every search word, so the products returned match
    # only some words. The assistant must say so instead of presenting them as exact.
    exact_match: bool = True
    # True when more products matched than are listed. Without sorting by price, the products
    # shown are NOT necessarily the cheapest or the best, so nothing may be claimed about that.
    more_available: bool = False


class InventoryInfo(BaseModel):
    product_id: str
    product_title: str
    in_stock: bool  # True if any of the *requested* variants is in stock
    variants: list[Variant]  # only the variants that match the requested options
    available_options: dict[str, list[str]]  # all options that exist for this product


def collect_options(variants: list[Variant]) -> dict[str, list[str]]:
    """Gather every value that exists for each option, in first-seen order."""
    collected: dict[str, list[str]] = {}
    for variant in variants:
        for key, value in variant.options.items():
            values = collected.setdefault(key, [])
            if value not in values:
                values.append(value)
    return collected

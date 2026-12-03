"""A fake store that follows the CommerceAdapter contract.

It answers from an in-memory catalogue. Each instance has its OWN catalogue, so one
project's mock store can never return another project's products.
"""

import re
from collections.abc import Mapping, Sequence

from app.commerce.adapter import Capability
from app.commerce.mock_data import RawProduct
from app.commerce.models import (
    InventoryInfo,
    Product,
    ProductSummary,
    SearchCriteria,
    SearchResult,
    Variant,
    collect_options,
    format_price_range,
)

LOW_STOCK_THRESHOLD = 3  # this many or fewer left counts as "low stock"
SHORT_DESCRIPTION_CHARS = 120

# Everyday words that carry no meaning for a product search.
_STOPWORDS = frozenset(
    "a an the for in under below above over me show do you have any with and of to on "
    "some find looking want need i my is are this that it please can could get give "
    "use used size colour color".split()
)


def _tokens(text: str) -> list[str]:
    """Lower-case words, with a plural 's' removed ('shoes' and 'shoe' match)."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words]


def _search_words(query: str | None) -> list[str]:
    return [t for t in _tokens(query or "") if t not in _STOPWORDS]


class MockCommerceAdapter:
    def __init__(self, catalogue: Sequence[RawProduct], expose_quantities: bool = False) -> None:
        self._products = {p.id: p for p in catalogue}
        # "Inventory, where permitted" (Scope 5.6): exact counts are hidden by default.
        self._expose_quantities = expose_quantities

    @property
    def capabilities(self) -> frozenset[Capability]:
        supported = {Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.PRICE_SORTING}
        if self._expose_quantities:
            supported.add(Capability.EXACT_STOCK_QUANTITIES)
        return frozenset(supported)

    # --- conversion from raw data to the common shapes ---

    def _variant(self, product: RawProduct, index: int) -> Variant:
        raw = product.variants[index]
        title = " / ".join(raw.options.values())
        return Variant(
            id=raw.id,
            title=title,
            options=dict(raw.options),
            price_minor=raw.price_minor,
            in_stock=raw.quantity > 0,
            low_stock=0 < raw.quantity <= LOW_STOCK_THRESHOLD,
            quantity=raw.quantity if self._expose_quantities else None,
        )

    def _to_product(self, product: RawProduct) -> Product:
        return Product(
            id=product.id,
            title=product.title,
            description=product.description,
            category=product.category,
            url=product.url,
            image_url=product.image_url,
            currency=product.currency,
            variants=[self._variant(product, i) for i in range(len(product.variants))],
        )

    def _to_summary(self, product: RawProduct) -> ProductSummary:
        prices = [v.price_minor for v in product.variants]
        description = product.description
        if len(description) > SHORT_DESCRIPTION_CHARS:
            description = description[: SHORT_DESCRIPTION_CHARS - 1].rstrip() + "…"
        return ProductSummary(
            id=product.id,
            title=product.title,
            category=product.category,
            short_description=description,
            currency=product.currency,
            price_from_minor=min(prices),
            price_to_minor=max(prices),
            price_display=format_price_range(min(prices), max(prices), product.currency),
            in_stock=any(v.quantity > 0 for v in product.variants),
            url=product.url,
            image_url=product.image_url,
        )

    # --- the CommerceAdapter contract ---

    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        candidates = [p for p in self._products.values() if self._passes_filters(p, criteria)]
        words = _search_words(criteria.query)

        exact_match = True
        if words:
            scored = [(self._score(p, words), p) for p in candidates]
            all_words = [(s, p) for s, p in scored if s[1] == len(words)]  # every word found
            if all_words:
                ranked = all_words
            else:
                ranked = [(s, p) for s, p in scored if s[1] > 0]  # some words found
                exact_match = False
            ranked.sort(key=lambda sp: (-sp[0][0], min(v.price_minor for v in sp[1].variants), sp[1].title))
            matched = [p for _, p in ranked]
        else:
            # No keywords: browse, cheapest first.
            matched = sorted(candidates, key=lambda p: (min(v.price_minor for v in p.variants), p.title))

        if criteria.sort == "price_asc":
            matched.sort(key=lambda p: (min(v.price_minor for v in p.variants), p.title))
        elif criteria.sort == "price_desc":
            matched.sort(key=lambda p: (-max(v.price_minor for v in p.variants), p.title))

        return SearchResult(
            products=[self._to_summary(p) for p in matched[: criteria.limit]],
            total_matches=len(matched),
            exact_match=exact_match,
            more_available=len(matched) > criteria.limit,
        )

    def get_product(self, product_id: str) -> Product | None:
        product = self._products.get(product_id)
        return self._to_product(product) if product else None

    def check_inventory(
        self, product_id: str, options: Mapping[str, str] | None = None
    ) -> InventoryInfo | None:
        raw = self._products.get(product_id)
        if raw is None:
            return None
        product = self._to_product(raw)
        wanted = {k.lower(): v.lower() for k, v in (options or {}).items() if v}
        matching = [v for v in product.variants if self._variant_matches(v, wanted)]
        return InventoryInfo(
            product_id=product.id,
            product_title=product.title,
            in_stock=any(v.in_stock for v in matching),
            variants=matching,
            available_options=collect_options(product.variants),
        )

    # --- helpers ---

    @staticmethod
    def _variant_matches(variant: Variant, wanted: Mapping[str, str]) -> bool:
        """True if the variant has every wanted option value (ignoring upper/lower case)."""
        have = {k.lower(): v.lower() for k, v in variant.options.items()}
        return all(have.get(key) == value for key, value in wanted.items())

    @staticmethod
    def _passes_filters(product: RawProduct, criteria: SearchCriteria) -> bool:
        prices = [v.price_minor for v in product.variants]
        if criteria.category:
            # A category is a soft keyword, like on Shopify (where it becomes a search word):
            # "shoes" must find products filed under "footwear" because their tags say shoes.
            wanted = {t for t in _tokens(criteria.category) if t not in _STOPWORDS}
            have = set(_tokens(product.category)) | set(_tokens(" ".join(product.tags))) | set(_tokens(product.title))
            if wanted and not (wanted & have):
                return False
        if criteria.max_price_minor is not None and min(prices) > criteria.max_price_minor:
            return False
        if criteria.min_price_minor is not None and max(prices) < criteria.min_price_minor:
            return False
        if criteria.in_stock_only and not any(v.quantity > 0 for v in product.variants):
            return False
        return True

    @staticmethod
    def _score(product: RawProduct, words: list[str]) -> tuple[int, int]:
        """Return (relevance score, number of search words found)."""
        title = set(_tokens(product.title))
        labels = set(_tokens(product.category)) | set(_tokens(" ".join(product.tags)))
        everything = set(_tokens(product.description))
        for variant in product.variants:
            everything |= set(_tokens(" ".join(variant.options.values())))
        score = found = 0
        for word in words:
            points = 3 if word in title else 2 if word in labels else 1 if word in everything | title | labels else 0
            score += points
            found += 1 if points else 0
        return score, found

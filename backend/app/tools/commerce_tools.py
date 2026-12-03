"""The three store tools: search_products, get_product_details, check_inventory.

Each handler receives arguments that were ALREADY validated and a trusted ToolContext.
It reaches the store only through the context, so it can only ever see its own project's
store. Handlers return plain data. "Does not exist" is raised as ToolNotFoundError, and
real failures are raised too; the executor turns both into safe results.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.commerce.adapter import Capability, require_capability, supports
from app.commerce.models import SearchCriteria
from app.tools.context import ToolContext
from app.tools.errors import ToolNotFoundError
from app.tools.normalize import normalize_size
from app.tools.schemas import CheckInventoryArgs, CompareProductsArgs, GetProductDetailsArgs, SearchProductsArgs


# A real product can have 100 variants (every size in every colour). Listing them all would
# flood the AI (and cost money), so at most this many are shown. The product's full set of
# sizes and colours is always given in `available_options`, and check_inventory answers for
# one specific size or colour.
MAX_VARIANTS_SHOWN = 40


def _cap_variants(data: dict[str, Any]) -> dict[str, Any]:
    total = len(data["variants"])
    if total > MAX_VARIANTS_SHOWN:
        data["variants"] = data["variants"][:MAX_VARIANTS_SHOWN]
        data["variants_total"] = total
        data["note"] = (
            f"Only the first {MAX_VARIANTS_SHOWN} of {total} variants are listed. available_options lists every "
            "size and colour; use check_inventory with a size and/or colour to check a specific one."
        )
    return data


def _to_minor(rupees: float | None) -> int | None:
    """Rupees (what customers say) to paise (what we store), without float rounding errors."""
    if rupees is None:
        return None
    return int((Decimal(str(rupees)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def search_products(args: SearchProductsArgs, context: ToolContext) -> dict[str, Any]:
    adapter = context.commerce()
    require_capability(adapter, Capability.PRODUCT_SEARCH)
    sort = args.sort
    sort_note = None
    if sort != "relevance" and not supports(adapter, Capability.PRICE_SORTING):
        sort = "relevance"  # this platform cannot order by price: search normally and say so
        sort_note = (
            "This store platform cannot sort by price, so the products are in best-match order. "
            "Do not call any of them the cheapest or most expensive."
        )
    criteria = SearchCriteria(
        query=args.query,
        category=args.category,
        min_price_minor=_to_minor(args.min_price),
        max_price_minor=_to_minor(args.max_price),
        in_stock_only=args.in_stock_only,
        limit=args.limit,
        sort=sort,
    )
    result = adapter.search_products(criteria)
    data = result.model_dump(mode="json")
    notes: list[str] = [sort_note] if sort_note else []
    if not result.products:
        notes.append(
            "No products matched. Do not invent any. You may suggest fewer keywords or "
            "different filters."
        )
    else:
        if not result.exact_match:
            notes.append(
                "No product matched all the keywords. These match only some of them, so say "
                "clearly that they are not exact matches."
            )
        if result.more_available:
            order = {"price_asc": "cheapest first", "price_desc": "most expensive first"}.get(
                sort, "best match first (NOT by price)"
            )
            notes.append(
                f"More products match than the {len(result.products)} listed, which are ordered {order}. "
                "Say that there are more. Do not call a listed product the cheapest, best or only one "
                "unless the list was sorted by price for that purpose (sort price_asc or price_desc)."
            )
    if notes:
        data["note"] = " ".join(notes)
    return data


def get_product_details(args: GetProductDetailsArgs, context: ToolContext) -> dict[str, Any]:
    adapter = context.commerce()
    require_capability(adapter, Capability.PRODUCT_DETAILS)
    product = adapter.get_product(args.product_id)
    if product is None:
        raise ToolNotFoundError("No product with that id. Use search_products to find valid ids.")
    return _cap_variants(product.model_dump(mode="json"))


def check_inventory(args: CheckInventoryArgs, context: ToolContext) -> dict[str, Any]:
    options: dict[str, str] = {}
    size = normalize_size(args.size)
    if size:
        options["size"] = size
    if args.color:
        options["color"] = args.color

    adapter = context.commerce()
    require_capability(adapter, Capability.INVENTORY)
    info = adapter.check_inventory(args.product_id, options or None)
    if info is None:
        raise ToolNotFoundError("No product with that id. Use search_products to find valid ids.")
    data = _cap_variants(info.model_dump(mode="json"))
    if options and not info.variants:
        data["note"] = (
            "That combination does not exist for this product. available_options lists the "
            "sizes and colours that do."
        )
    return data


MAX_COMPARED_DESCRIPTION_CHARS = 300


def compare_products(args: CompareProductsArgs, context: ToolContext) -> dict[str, Any]:
    """Two to four products side by side, from the store's own data, with the price comparison worked out here
    so the AI never has to do (or get wrong) the arithmetic."""
    adapter = context.commerce()
    require_capability(adapter, Capability.PRODUCT_DETAILS)

    found = []
    not_found: list[str] = []
    for product_id in args.product_ids:
        product = adapter.get_product(product_id)
        if product is None:
            not_found.append(product_id)
        else:
            found.append(product)
    if len(found) < 2:
        raise ToolNotFoundError(
            "Fewer than two of those products exist in this store. Use search_products to find valid ids."
        )

    rows = [
        {
            "id": p.id,
            "title": p.title,
            "category": p.category,
            "price_display": p.price_display,
            "price_from_minor": p.price_from_minor,
            "price_to_minor": p.price_to_minor,
            "currency": p.currency,
            "in_stock": p.in_stock,
            "available_options": p.available_options,
            "description": p.description[:MAX_COMPARED_DESCRIPTION_CHARS],
            "url": p.url,
            "image_url": p.image_url,
        }
        for p in found
    ]
    data: dict[str, Any] = {"products": rows}
    notes = [
        "Compare ONLY using the fields shown here. Do not add details (materials, sizes, quality) that are not in "
        "the result. Prices are compared by the lowest price each product starts at."
    ]
    if len({p.currency for p in found}) == 1:
        lowest = min(p.price_from_minor for p in found)
        highest = max(p.price_from_minor for p in found)
        data["lowest_starting_price_ids"] = [p.id for p in found if p.price_from_minor == lowest]
        data["highest_starting_price_ids"] = [p.id for p in found if p.price_from_minor == highest]
        if lowest == highest:
            notes.append("These products start at the same price.")
    else:
        notes.append("These products are priced in different currencies, so their prices cannot be compared.")
    if not_found:
        data["not_found"] = not_found
        notes.append("Some ids do not exist in this store and were left out: say which were not found.")
    data["note"] = " ".join(notes)
    return data

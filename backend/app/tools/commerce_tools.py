"""The three store tools: search_products, get_product_details, check_inventory.

Each handler receives arguments that were ALREADY validated and a trusted ToolContext.
It reaches the store only through the context, so it can only ever see its own project's
store. Handlers return plain data. "Does not exist" is raised as ToolNotFoundError, and
real failures are raised too; the executor turns both into safe results.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.commerce.models import SearchCriteria
from app.tools.context import ToolContext
from app.tools.errors import ToolNotFoundError
from app.tools.normalize import normalize_size
from app.tools.schemas import CheckInventoryArgs, GetProductDetailsArgs, SearchProductsArgs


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
    criteria = SearchCriteria(
        query=args.query,
        category=args.category,
        min_price_minor=_to_minor(args.min_price),
        max_price_minor=_to_minor(args.max_price),
        in_stock_only=args.in_stock_only,
        limit=args.limit,
        sort=args.sort,
    )
    result = context.commerce().search_products(criteria)
    data = result.model_dump(mode="json")
    notes: list[str] = []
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
                args.sort, "best match first (NOT by price)"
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
    product = context.commerce().get_product(args.product_id)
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

    info = context.commerce().check_inventory(args.product_id, options or None)
    if info is None:
        raise ToolNotFoundError("No product with that id. Use search_products to find valid ids.")
    data = _cap_variants(info.model_dump(mode="json"))
    if options and not info.variants:
        data["note"] = (
            "That combination does not exist for this product. available_options lists the "
            "sizes and colours that do."
        )
    return data


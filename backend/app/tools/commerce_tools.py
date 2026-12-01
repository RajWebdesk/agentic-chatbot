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
    )
    result = context.commerce().search_products(criteria)
    data = result.model_dump(mode="json")
    if not result.products:
        data["note"] = (
            "No products matched. Do not invent any. You may suggest fewer keywords or "
            "different filters."
        )
    elif not result.exact_match:
        data["note"] = (
            "No product matched all the keywords. These match only some of them, so say "
            "clearly that they are not exact matches."
        )
    return data


def get_product_details(args: GetProductDetailsArgs, context: ToolContext) -> dict[str, Any]:
    product = context.commerce().get_product(args.product_id)
    if product is None:
        raise ToolNotFoundError("No product with that id. Use search_products to find valid ids.")
    return product.model_dump(mode="json")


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
    data = info.model_dump(mode="json")
    if options and not info.variants:
        data["note"] = (
            "That combination does not exist for this product. available_options lists the "
            "sizes and colours that do."
        )
    return data


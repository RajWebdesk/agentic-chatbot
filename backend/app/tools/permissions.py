"""Which tools each project may use.

TEMPORARY (until Phase 6/7): a fixed table. Later this comes from each project's saved
chatbot configuration (Phase 7 dashboard). The rule that stays: a project that is not
listed may use NO tools (fail closed), and the AI never decides what it is allowed to use.
"""

import uuid

from app.models import DEFAULT_PROJECT_ID

ALL_TOOL_NAMES = frozenset(
    {"search_products", "get_product_details", "compare_products", "check_inventory", "search_knowledge", "request_human_help"}
)

# Order lookup is NOT in the list above: it is added for a project only when its store connection holds the order-reading
# token (Phase 9, D-085), so a merchant opts in by adding that token.
ORDER_TOOL_NAMES = frozenset({"lookup_order", "check_return_eligibility", "request_return"})

# Cart tools are offered only when the project's store platform can hold carts (Phase 9, task 9.8).
CART_TOOL_NAMES = frozenset({"get_cart", "change_cart"})

# Offered only when picture search is on and this project's Shopify pictures have been read (D-109).
PICTURE_TOOL_NAMES = frozenset({"search_by_picture"})

_ALLOWED_TOOLS: dict[uuid.UUID, frozenset[str]] = {
    DEFAULT_PROJECT_ID: ALL_TOOL_NAMES,
}


def get_allowed_tools(project_id: uuid.UUID) -> frozenset[str]:
    return _ALLOWED_TOOLS.get(project_id, frozenset())

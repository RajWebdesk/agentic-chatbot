"""Which tools each project may use.

TEMPORARY (until Phase 6/7): a fixed table. Later this comes from each project's saved
chatbot configuration (Phase 7 dashboard). The rule that stays: a project that is not
listed may use NO tools (fail closed), and the AI never decides what it is allowed to use.
"""

import uuid

from app.models import DEFAULT_PROJECT_ID

ALL_TOOL_NAMES = frozenset(
    {"search_products", "get_product_details", "compare_products", "check_inventory", "search_knowledge"}
)

_ALLOWED_TOOLS: dict[uuid.UUID, frozenset[str]] = {
    DEFAULT_PROJECT_ID: ALL_TOOL_NAMES,
}


def get_allowed_tools(project_id: uuid.UUID) -> frozenset[str]:
    return _ALLOWED_TOOLS.get(project_id, frozenset())

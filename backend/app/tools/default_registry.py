"""The standard set of tools, with the descriptions the AI reads.

The descriptions matter: they are how the AI decides WHEN to use each tool. They also
repeat the honesty rules, because the AI reads them at the moment it is choosing.
"""

from app.tools import commerce_tools, knowledge_tools
from app.tools.base import Tool
from app.tools.registry import ToolRegistry
from app.tools.schemas import (
    CheckInventoryArgs,
    CompareProductsArgs,
    GetProductDetailsArgs,
    SearchKnowledgeArgs,
    SearchProductsArgs,
)


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        Tool(
            name="search_products",
            description=(
                "Search the store's product catalogue by keywords and optional filters "
                "(category, price range, in-stock only). Use it whenever the customer asks "
                "about products, prices, availability or recommendations. Gift cards, vouchers, "
                "accessories and add-ons are products too: search for them here. Returns product "
                "ids to use with the other tools. For 'cheapest' or 'most expensive' questions set "
                "sort to price_asc or price_desc. Quote prices exactly as given in price_display. "
                "Never mention products that are not in the results."
            ),
            args_model=SearchProductsArgs,
            handler=commerce_tools.search_products,
        )
    )
    registry.register(
        Tool(
            name="get_product_details",
            description=(
                "Get the full details of ONE product: description and every size/colour "
                "variant with its price and stock status. Use it when the customer asks "
                "about a specific product, after finding its id with search_products."
            ),
            args_model=GetProductDetailsArgs,
            handler=commerce_tools.get_product_details,
        )
    )
    registry.register(
        Tool(
            name="compare_products",
            description=(
                "Compare two to four products side by side: price, stock, available options (sizes and "
                "colours), category and a short description. Use it when the customer asks which product is "
                "cheaper, better or different, or to compare specific products, after finding their ids with "
                "search_products. Use only the fields returned; do not add details that are not in the result."
            ),
            args_model=CompareProductsArgs,
            handler=commerce_tools.compare_products,
        )
    )
    registry.register(
        Tool(
            name="check_inventory",
            description=(
                "Check whether a product, or a specific size and/or colour of it, is in "
                "stock. Use it for questions like 'do you have this in medium?'. If that "
                "combination does not exist, available_options lists what does."
            ),
            args_model=CheckInventoryArgs,
            handler=commerce_tools.check_inventory,
        )
    )
    registry.register(
        Tool(
            name="search_knowledge",
            description=(
                "Search the store's own policies and information (returns, refunds, "
                "shipping, warranty, payments, contact). Use it for any question about the "
                "store's rules, never for questions about products. Answer ONLY from the snippets returned and say which "
                "document they came from; if nothing is found, say you do not have that "
                "information."
            ),
            args_model=SearchKnowledgeArgs,
            handler=knowledge_tools.search_knowledge,
        )
    )
    return registry


default_registry = build_default_registry()

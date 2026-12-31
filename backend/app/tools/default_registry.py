"""The standard set of tools, with the descriptions the AI reads.

The descriptions matter: they are how the AI decides WHEN to use each tool. They also
repeat the honesty rules, because the AI reads them at the moment it is choosing.
"""

from app.tools import commerce_tools, knowledge_tools, support_tools
from app.tools.base import Tool
from app.tools.registry import ToolRegistry
from app.tools.schemas import (
    ChangeCartArgs,
    CheckInventoryArgs,
    CheckReturnEligibilityArgs,
    CompareProductsArgs,
    GetCartArgs,
    GetProductDetailsArgs,
    LookupOrderArgs,
    RequestHumanHelpArgs,
    RequestReturnArgs,
    SearchByPictureArgs,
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
            name="search_by_picture",
            description=(
                "Find products by how they LOOK, from their pictures. Use it first, instead of search_products, whenever the "
                "customer describes a look (a colour, a design, pattern or style, or what is drawn on it) or sent a photo "
                "of the product they want: titles and descriptions often do not say these things. Each result says how it "
                "matches. Never mention products that are not in the results."
            ),
            args_model=SearchByPictureArgs,
            handler=commerce_tools.search_by_picture,
            timeout_seconds=45.0,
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
                "Search the store's own documents: policies (returns, shipping, warranty, payments, contact) and anything "
                "else about the business. Never use it for questions about products. Answer ONLY from the snippets returned and say which "
                "document they came from; if nothing is found, say you do not have that "
                "information."
            ),
            args_model=SearchKnowledgeArgs,
            handler=knowledge_tools.search_knowledge,
        )
    )
    registry.register(
        Tool(
            name="request_human_help",
            description=(
                "Ask the store's team to follow up with the customer. Use it when the customer asks for a person, when you "
                "cannot help (a complaint, a problem you have no tool for, a refusal you cannot resolve), or when the customer "
                "is upset. Ask for nothing sensitive. Afterwards say the team has been asked to follow up, with the support "
                "email if given; promise no time or outcome."
            ),
            args_model=RequestHumanHelpArgs,
            handler=support_tools.request_human_help,
        )
    )
    registry.register(
        Tool(
            name="lookup_order",
            description=(
                "Look up ONE customer's order: its status, items, total and shipment tracking. Use it only when the "
                "customer asks about their own order (where is it, has it shipped, what did I order). You must have BOTH "
                "the order number AND the email address or phone number used when ordering: ask for whatever is missing "
                "first, never guess, and never use details from a different order. The customer's contact details are not "
                "returned and must never be repeated. If nothing is found, say no order was found with those details and "
                "ask them to check them; do not say which part was wrong. Only report what the result shows: no invented "
                "delivery dates, statuses or tracking numbers. You cannot change, cancel or refund orders."
            ),
            args_model=LookupOrderArgs,
            handler=commerce_tools.lookup_order,
            redact=commerce_tools.redact_lookup_order,
        )
    )
    registry.register(
        Tool(
            name="check_return_eligibility",
            description=(
                "Check whether an order may have a return requested (cancelled? shipped? inside the return window?). Only "
                "for an order the customer has already proved is theirs with lookup_order in this chat. Read-only. Report "
                "the result as given and use search_knowledge for the store's written return policy."
            ),
            args_model=CheckReturnEligibilityArgs,
            handler=commerce_tools.check_return_eligibility_tool,
        )
    )
    registry.register(
        Tool(
            name="request_return",
            description=(
                "PROPOSE a return request for a verified order when the customer clearly wants to return it. Ask for the "
                "reason first. This sends NOTHING: the customer must press a Confirm button shown in the chat. You cannot "
                "confirm, approve or refund. Check eligibility first; only an eligible order can be proposed."
            ),
            args_model=RequestReturnArgs,
            handler=commerce_tools.request_return,
        )
    )
    registry.register(
        Tool(
            name="get_cart",
            description=(
                "Show what is in the customer's shopping cart right now (items, quantities, prices, subtotal and the "
                "store's checkout link). Use it when the customer asks about their cart, before changing a line, or to "
                "re-check after a change. The cart is always the current customer's own."
            ),
            args_model=GetCartArgs,
            handler=commerce_tools.get_cart,
        )
    )
    registry.register(
        Tool(
            name="change_cart",
            description=(
                "Add items to the customer's cart, change a line's quantity, or remove a line, ONLY when the customer "
                "clearly asks for it. To add, you need the exact variant id of the size/colour from a product's details: "
                "if the product has several options, ask which one first and never pick for the customer. Lines are "
                "referred to by the line number in the latest cart. Report what the cart now holds, not what was asked. "
                "You cannot pay or place the order: give the checkout link and the customer pays on the store's page. "
                "If the store refuses (out of stock, too many), tell the customer plainly."
            ),
            args_model=ChangeCartArgs,
            handler=commerce_tools.change_cart,
            changes_state=True,
        )
    )
    return registry


default_registry = build_default_registry()

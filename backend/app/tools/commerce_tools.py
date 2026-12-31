"""The three store tools: search_products, get_product_details, check_inventory.

Each handler receives arguments that were ALREADY validated and a trusted ToolContext.
It reaches the store only through the context, so it can only ever see its own project's
store. Handlers return plain data. "Does not exist" is raised as ToolNotFoundError, and
real failures are raised too; the executor turns both into safe results.
"""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.commerce.adapter import Capability, CartNotFoundError, cart_reader, cart_writer, order_adapter, require_capability, supports
from app.actions import ActionError
from app.returns import check_return_eligibility
from app.browser_cart import MAX_OPS_PER_REPLY, CartOp, numeric_variant_id
from app.commerce.models import Cart, CartChange, SearchCriteria, format_money
from app.pictures import search as picture_search
from app.tools.context import ToolContext
from app.tools.errors import ToolNotFoundError
from app.tools.normalize import normalize_size
from app.tools.schemas import (
    CheckInventoryArgs,
    CheckReturnEligibilityArgs,
    ChangeCartArgs,
    GetCartArgs,
    CompareProductsArgs,
    GetProductDetailsArgs,
    LookupOrderArgs,
    RequestReturnArgs,
    SearchByPictureArgs,
    SearchProductsArgs,
)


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
    if result.more_available:
        del data["total_matches"]  # only the page that was read was counted: it is not the shop's total (D-101)
    notes: list[str] = [sort_note] if sort_note else []
    if not result.products:
        notes.append(
            "No products matched. Do not invent any. You may suggest fewer keywords or "
            "different filters."
        )
        if "search_by_picture" in getattr(context, "allowed_tools", ()):
            notes.append("If the customer described how the product looks, or a kind of product, try search_by_picture before saying there is none.")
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


def search_by_picture(args: SearchByPictureArgs, context: ToolContext) -> dict[str, Any]:
    return picture_search.search(context, args)


def get_product_details(args: GetProductDetailsArgs, context: ToolContext) -> dict[str, Any]:
    adapter = context.commerce()
    require_capability(adapter, Capability.PRODUCT_DETAILS)
    product = adapter.get_product(args.product_id)
    if product is None:
        raise ToolNotFoundError("No product with that id. Use search_products to find valid ids.")
    data = _cap_variants(product.model_dump(mode="json"))
    # Variant prices are stored in minor units (2495). Give each one as text too ("₹24.95"): that is what the assistant says to the
    # customer, and the response check (app/agent/grounding.py) only accepts amounts that appear as text in a tool result.
    for variant in data["variants"]:
        variant["price_display"] = format_money(variant["price_minor"], product.currency)
    if len(data["variants"]) > 1 and "note" not in data:
        data["note"] = (
            "This product has several variants (see variants, each with its own id, price and stock). If the customer wants to buy "
            "or add it, list the variants with their prices and ask which one; never choose for them."
        )
    return data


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
    if options and not info.variants and info.variants_truncated:
        del data["in_stock"]
        data["note"] = (
            "This product has more variants than could be read, so that combination could NOT be checked. Do not say it "
            "does not exist or is out of stock: send the customer to the product page."
        )
    elif options and not info.variants:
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
        # An id is echoed only if it is not a web address: everything in a result counts as a link the answer may repeat.
        data["not_found"] = [i for i in not_found if "http" not in i.lower()]
        notes.append("Some ids do not exist in this store and were left out: say which were not found.")
    data["note"] = " ".join(notes)
    return data


NO_MATCH = (
    "No order was found with those details. Ask the customer to check the order number and the email address or phone "
    "number used when ordering. Do not say which of the two was wrong, and do not guess."
)
REDACTED_CONTACT = "[redacted]"


def redact_lookup_order(arguments: dict[str, Any]) -> dict[str, Any]:
    """What is stored in `tool_calls` for an order lookup: the contact the customer typed is never kept."""
    return {**arguments, "contact": REDACTED_CONTACT} if "contact" in arguments else dict(arguments)


def lookup_order(args: LookupOrderArgs, context: ToolContext) -> dict[str, Any]:
    """One customer's order, shown only if the order number AND the email or phone on the order both match.

    The visitor session (from the trusted context, never from the AI) is what the guessing limits count against. A wrong
    number, a wrong contact and an order of another store all give the same NO_MATCH answer.
    """
    adapter = order_adapter(context.commerce())
    if context.session_id is None:
        raise ToolNotFoundError(NO_MATCH)  # no visitor session: nothing to count tries against, so nothing is looked up
    attempts = context.order_attempts
    attempt = attempts.reserve(context.project_id, context.session_id, args.order_number)  # raises OrderLookupLimitedError
    try:
        order = adapter.find_order(args.order_number, args.contact)
    except Exception:
        attempts.settle(context.project_id, attempt, None)
        raise
    attempts.settle(context.project_id, attempt, order is not None)
    if order is None:
        raise ToolNotFoundError(NO_MATCH)
    context.verified.mark(context.project_id, context.session_id, args.order_number)  # proven for this chat; the contact is not kept
    data = order.model_dump(mode="json")
    notes = [
        "Say only what is in this result. The customer's email and phone are deliberately not included: never repeat or "
        "guess them. Quote the total exactly as total_display."
    ]
    if not order.shipments:
        notes.append("No shipment information is available yet: say so, and do not guess a delivery date.")
    elif not any(s.estimated_delivery for s in order.shipments):
        notes.append("The store gave no estimated delivery date: do not give one.")
    return {"order": data, "note": " ".join(notes)}


# --- carts (Phase 9, task 9.8) ---

CART_NOTE = (
    "This is what the STORE holds now: report these items, quantities and prices, never what was merely asked for, and say "
    "so if a quantity differs from what the customer wanted. Quote money exactly as shown (unit_price, subtotal). Tax, "
    "shipping and discounts are worked out at checkout, so do not state a final amount. You cannot take payment or place "
    "the order: when the customer is ready, give them checkout_url, where they pay on the store's own page. Refer to cart "
    "lines by their line number."
)


def _cart_for_the_ai(cart: Cart) -> dict[str, Any]:
    """The cart without the platform's cart id or line ids (they can unlock the cart): lines are numbered instead."""
    return {
        "lines": [
            {
                "line": number,
                "product": line.product_title,
                "variant": line.variant_title,
                "variant_id": line.variant_id,
                "quantity": line.quantity,
                "unit_price": format_money(line.unit_price_minor, cart.currency),
            }
            for number, line in enumerate(cart.lines, start=1)
        ],
        "total_quantity": cart.total_quantity,
        "subtotal": cart.subtotal_display,
        "checkout_url": cart.checkout_url,
    }


def _current_cart(context: ToolContext, reader) -> tuple[str | None, Cart | None]:
    """The visitor's cart id and the cart the store holds for it. A cart the store no longer has is forgotten."""
    if context.session_id is None:
        return None, None
    cart_id = context.carts.get(context.project_id, context.session_id)
    if cart_id is None:
        return None, None
    cart = reader.get_cart(cart_id)
    if cart is None:
        context.carts.clear(context.project_id, context.session_id)
        return None, None
    return cart_id, cart


# --- the shopper's own cart on a Shopify storefront (docs/BROWSER_CART_DESIGN.md) ---

BROWSER_CART_NOTE = (
    "This is the cart the customer sees on the store's website, as it was when they sent their message. Report these items, "
    "quantities and prices and quote money exactly as shown. Tax, shipping and discounts are worked out at checkout, so do not "
    "state a final amount. You cannot take payment: tell the customer to use their cart or the Checkout button the chat shows. "
    "Do not write any link. Refer to cart lines by their line number."
)
BROWSER_CHANGE_NOTE = (
    "These changes are being made in the customer's own cart on the store's website right now; the chat shows the store's "
    "confirmation or an error under your message. Use the present tense (\"I'm adding it to your cart now\") and never \"I have added it\", "
    "\"it is in your cart\" or \"done\", because the store may still refuse; do not state totals or the final contents, and do not write any link: tell the customer their cart will "
    "show it and that the Checkout button in the chat takes them to pay."
)


def _browser_cart_for_the_ai(cart) -> dict[str, Any]:
    subtotal = sum(line.unit_price_minor * line.quantity for line in cart.lines)
    return {
        "lines": [
            {
                "line": number,
                "product": line.product_title,
                "variant": line.variant_title if line.variant_title and line.variant_title != "Default Title" else None,
                "quantity": line.quantity,
                "unit_price": format_money(line.unit_price_minor, cart.currency),
            }
            for number, line in enumerate(cart.lines, start=1)
        ],
        "total_quantity": sum(line.quantity for line in cart.lines),
        "subtotal": format_money(subtotal, cart.currency),
    }


def _browser_get_cart(context: ToolContext) -> dict[str, Any]:
    cart = context.browser_cart
    if cart is None or not cart.lines:
        return {"cart": None, "note": "The customer's cart is empty. Offer to add items; use change_cart with op add."}
    return {"cart": _browser_cart_for_the_ai(cart), "note": BROWSER_CART_NOTE}


def _browser_change_cart(args: ChangeCartArgs, context: ToolContext) -> dict[str, Any]:
    """Queue operations for the widget to run on the shopper's own cart. Nothing is sent to the store from here."""
    cart = context.browser_cart
    lines = cart.lines if cart else []
    if len(context.cart_ops) + len(args.changes) > MAX_OPS_PER_REPLY:
        raise ToolNotFoundError("Too many cart changes at once. Make fewer changes.")
    queued: list[CartOp] = []
    for item in args.changes:
        if item.op == "add":
            variant = numeric_variant_id(item.variant_id or "")
            if variant is None:
                raise ToolNotFoundError(
                    "That variant id is not valid. Copy the exact variant id from the product's details; never invent one."
                )
            queued.append(CartOp(op="add", variant_id=variant, quantity=item.quantity or 1))
            continue
        if item.line is None or item.line > len(lines):
            raise ToolNotFoundError(
                "That cart line does not exist. Call get_cart to see the current lines and use their numbers."
                if lines else "The cart is empty, so there is nothing to change. Add an item first."
            )
        queued.append(CartOp(op="change", key=lines[item.line - 1].key, quantity=0 if item.op == "remove" else item.quantity or 1))
    context.cart_ops.extend(queued)  # only after every change was accepted
    return {
        "status": "sent to the customer's browser",
        "changes": [
            {"op": "add" if op.op == "add" else ("remove" if op.quantity == 0 else "set_quantity"), "quantity": op.quantity}
            for op in queued
        ],
        "note": BROWSER_CHANGE_NOTE,
    }


def get_cart(args: GetCartArgs, context: ToolContext) -> dict[str, Any]:
    if context.browser_cart is not None:
        return _browser_get_cart(context)
    reader = cart_reader(context.commerce())
    _, cart = _current_cart(context, reader)
    if cart is None or not cart.lines:
        return {"cart": None, "note": "The customer's cart is empty. Offer to add items; use change_cart with op add."}
    return {"cart": _cart_for_the_ai(cart), "note": CART_NOTE}


def change_cart(args: ChangeCartArgs, context: ToolContext) -> dict[str, Any]:
    """Add, change or remove items in THIS visitor's cart. The cart is chosen by the backend from the visitor session; the
    AI never names a cart. The store's own answer after the change is what is reported back."""
    if context.browser_cart is not None:
        return _browser_change_cart(args, context)
    writer = cart_writer(context.commerce())
    if context.session_id is None:
        raise ToolNotFoundError("A cart cannot be used in this chat.")
    cart_id, current = _current_cart(context, writer)
    lines = current.lines if current else []
    changes: list[CartChange] = []
    for item in args.changes:
        line_id = None
        if item.op != "add":
            if item.line is None or item.line > len(lines):
                raise ToolNotFoundError(
                    "That cart line does not exist. Call get_cart to see the current lines and use their numbers."
                    if lines else "The cart is empty, so there is nothing to change. Add an item first."
                )
            line_id = lines[item.line - 1].line_id
        changes.append(CartChange(op=item.op, variant_id=item.variant_id, line_id=line_id, quantity=item.quantity))
    try:
        if cart_id is None:
            if any(change.op != "add" for change in changes):
                raise ToolNotFoundError("The cart is empty, so there is nothing to change. Add an item first.")
            cart = writer.create_cart(changes)
            context.carts.set(context.project_id, context.session_id, cart.id)
        else:
            cart = writer.change_cart(cart_id, changes)
    except CartNotFoundError:
        context.carts.clear(context.project_id, context.session_id)  # the store dropped it: the next add starts a new cart
        raise
    return {"cart": _cart_for_the_ai(cart) if cart.lines else None, "note": CART_NOTE}


# --- returns (Phase 9, tasks 9.9 and 9.13) ---

NOT_PROVEN = (
    "This order has not been verified in this chat. Ask the customer for the order number and the email address or phone "
    "number used when ordering, then use lookup_order. Never skip this and never guess."
)


def _proven_order(context: ToolContext, order_number: str):
    """The order, but only if this visitor already proved it is theirs (lookup_order) in this chat."""
    adapter = order_adapter(context.commerce())
    if context.session_id is None or not context.verified.is_verified(context.project_id, context.session_id, order_number):
        raise ToolNotFoundError(NOT_PROVEN)
    order = adapter.get_order(order_number)
    if order is None:
        raise ToolNotFoundError(NO_MATCH)
    return order


def check_return_eligibility_tool(args: CheckReturnEligibilityArgs, context: ToolContext) -> dict[str, Any]:
    order = _proven_order(context, args.order_number)
    result = check_return_eligibility(order)
    return {
        "order_number": order.number,
        "eligible_to_request_a_return": result.eligible,
        "reason_code": result.code,
        "explanation": result.message,
        "days_since_order": result.days_since_order,
        "return_window_days": result.window_days,
        "note": (
            "This is a standard check from the order date, not the store's written policy. For conditions (condition of "
            "the goods, exceptions, who pays shipping) use search_knowledge and quote the store's policy; if they differ, "
            "the written policy wins and a person reviews every request. You cannot approve, refund or send anything yourself."
        ),
    }


def request_return(args: RequestReturnArgs, context: ToolContext) -> dict[str, Any]:
    """PROPOSES a return request. Nothing is sent until the customer presses the Confirm button in the chat window: you have
    no tool for that, and typing 'yes' does not count."""
    order = _proven_order(context, args.order_number)
    try:
        proposal = context.actions.propose_return(context.project_id, context.session_id, order, args.reason)
    except ActionError as error:
        raise ToolNotFoundError(str(error)) from error
    return {
        "action_proposed": True,
        "action_id": str(proposal.action_id),
        "summary": proposal.summary,
        "note": (
            "NOTHING HAS BEEN SENT. A Confirm button is now shown to the customer under your reply. Tell them plainly what "
            "will be requested (the summary) and that they must press Confirm to send it, or Cancel. Do not say the request "
            "was made, approved or refunded. If they type 'yes' in the chat, remind them to press the button. The request "
            "only goes to the store's team for review."
        ),
    }

"""Is this order allowed to have a return requested? (Phase 9, task 9.9 and 9.12.)

Decided HERE, from the order's own facts, never from what the AI or the customer says. Read-only.

The window is counted from the ORDER date, which is the only date every platform gives us (the delivery date is not in the
normalized order). That is stricter than most stores' real rules, so a "no" here can be wrong in the customer's favour; the
tool tells the AI to say the store's own written policy decides, and a human reviews every request anyway.
"""

from dataclasses import dataclass
from datetime import datetime, timezone

from app.commerce.models import Order
from app.config import settings


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    code: str  # eligible | cancelled | not_shipped | already_refunded | window_closed
    message: str
    days_since_order: int
    window_days: int


def check_return_eligibility(order: Order, *, now: datetime | None = None, window_days: int | None = None) -> Eligibility:
    now = now or datetime.now(timezone.utc)
    window = window_days or settings.return_window_days
    days = max((now - order.placed_at).days, 0)

    def result(eligible: bool, code: str, message: str) -> Eligibility:
        return Eligibility(eligible, code, message, days, window)

    if order.cancelled:
        return result(False, "cancelled", "This order was cancelled, so there is nothing to return.")
    if order.payment in ("refunded", "voided"):
        return result(False, "already_refunded", "This order has already been refunded.")
    if order.fulfilment == "unfulfilled":
        return result(False, "not_shipped", "This order has not shipped yet, so it cannot be returned. It may still be cancellable: ask the store.")
    if days > window:
        return result(False, "window_closed", f"This order is {days} days old, which is past the {window}-day return window.")
    return result(True, "eligible", f"This order is {days} days old, inside the {window}-day return window, and has shipped.")


def order_snapshot(order: Order) -> dict:
    """The order facts a proposed action was based on. Compared again at confirm time: any change stops the action."""
    return {
        "placed_at": order.placed_at.isoformat(),
        "cancelled": order.cancelled,
        "fulfilment": order.fulfilment,
        "payment": order.payment,
        "total_minor": order.total_minor,
        "lines": [[line.title, line.variant_title, line.quantity] for line in order.lines],
    }

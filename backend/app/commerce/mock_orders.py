"""A fake store that can also look up orders and keep carts (Phase 9, task 9.1).

For development and tests only. It exists so the order and cart tools, the shared adapter contract tests and the
safe-action framework have a platform that supports everything, next to the real ones that support less. The plain
`MockCommerceAdapter` stays products-only, like Shopify today. Each instance has its OWN orders and carts.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.commerce.adapter import Capability, CartNotFoundError, CartRefusedError
from app.commerce.contact import contact_matches, normalize_order_number
from app.commerce.mock_data import RawProduct, RawVariant
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.models import MAX_CART_LINES, MAX_LINE_QUANTITY, Cart, CartChange, CartLine, Order, OrderLine, Shipment

CHECKOUT_BASE = "https://shop.example.test/checkout"  # ".test" can never be a real website
CART_NOT_FOUND = "That cart could not be found."


@dataclass(frozen=True)
class MockOrder:
    """An order plus the PRIVATE contact details it is checked against. The contact never leaves this module."""

    order: Order
    email: str
    phone: str


def _days_ago(days: int) -> datetime:
    """Demo orders are dated relative to now, so the return window (30 days) never runs out on them."""
    return (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0)


DEMO_ORDERS: tuple[MockOrder, ...] = (
    MockOrder(
        order=Order(
            number="1001",
            placed_at=_days_ago(5),
            fulfilment="fulfilled",
            payment="paid",
            currency="INR",
            total_minor=359800,
            lines=[OrderLine(title="Trail Runner Shoes", variant_title="Black / 9", quantity=2)],
            shipments=[Shipment(carrier="Example Courier", tracking_number="EX123456789", tracking_url="https://track.example.test/EX123456789", status="in_transit")],
        ),
        email="customer.one@example.test",
        phone="+91 90000 00001",
    ),
    MockOrder(
        order=Order(
            number="1002",
            placed_at=_days_ago(1),
            fulfilment="unfulfilled",
            payment="pending",
            currency="INR",
            total_minor=129900,
            lines=[OrderLine(title="Canvas Backpack", quantity=1)],
        ),
        email="customer.two@example.test",
        phone="+91 90000 00002",
    ),
)


class MockFullAdapter(MockCommerceAdapter):
    def __init__(self, catalogue: Sequence[RawProduct], orders: Sequence[MockOrder] = DEMO_ORDERS, expose_quantities: bool = False) -> None:
        super().__init__(catalogue, expose_quantities)
        self._orders = {normalize_order_number(o.order.number): o for o in orders}
        self._carts: dict[str, list[tuple[str, str, int]]] = {}  # cart id -> [(line id, variant id, quantity)]
        self._variants: dict[str, tuple[RawProduct, RawVariant]] = {v.id: (p, v) for p in catalogue for v in p.variants}

    @property
    def capabilities(self) -> frozenset[Capability]:
        return super().capabilities | {
            Capability.ORDER_LOOKUP,
            Capability.SHIPMENT_TRACKING,
            Capability.CART_READ,
            Capability.CART_WRITE,
            Capability.RETURN_ELIGIBILITY,
        }

    # --- orders ---

    def find_order(self, order_number: str, contact: str) -> Order | None:
        found = self._orders.get(normalize_order_number(order_number))
        if found is None or not contact_matches(contact, found.email, found.phone):
            return None  # unknown order and wrong contact are indistinguishable
        return found.order

    def get_order(self, order_number: str) -> Order | None:
        found = self._orders.get(normalize_order_number(order_number))
        return found.order if found else None

    # --- carts ---

    def _view(self, cart_id: str) -> Cart:
        lines = []
        for line_id, variant_id, quantity in self._carts[cart_id]:
            product, variant = self._variants[variant_id]
            title = " / ".join(variant.options.values()) or None
            lines.append(CartLine(line_id=line_id, variant_id=variant_id, product_title=product.title, variant_title=title,
                                  quantity=quantity, unit_price_minor=variant.price_minor))
        currency = next(iter(self._variants.values()))[0].currency if self._variants else "INR"
        return Cart(id=cart_id, currency=currency, lines=lines, checkout_url=f"{CHECKOUT_BASE}/{cart_id}" if lines else None)

    def get_cart(self, cart_id: str) -> Cart | None:
        return self._view(cart_id) if cart_id in self._carts else None

    def create_cart(self, changes: list[CartChange]) -> Cart:
        cart_id = uuid.uuid4().hex
        self._carts[cart_id] = []
        try:
            return self.change_cart(cart_id, changes)
        except CartRefusedError:
            del self._carts[cart_id]  # a refused first change leaves no empty cart behind
            raise

    def change_cart(self, cart_id: str, changes: list[CartChange]) -> Cart:
        if cart_id not in self._carts:
            raise CartNotFoundError(CART_NOT_FOUND)
        lines = list(self._carts[cart_id])  # work on a copy: all changes apply or none do
        for change in changes:
            if change.op == "add":
                if change.variant_id not in self._variants:
                    raise CartRefusedError("That product could not be found.")
                existing = next((i for i, (_, v, _) in enumerate(lines) if v == change.variant_id), None)
                if existing is not None:
                    line_id, variant_id, quantity = lines[existing]
                    lines[existing] = (line_id, variant_id, quantity + (change.quantity or 0))
                else:
                    lines.append((uuid.uuid4().hex, change.variant_id, change.quantity or 0))
            else:
                index = next((i for i, (line_id, _, _) in enumerate(lines) if line_id == change.line_id), None)
                if index is None:
                    raise CartRefusedError("That item is not in the cart.")
                if change.op == "remove":
                    del lines[index]
                else:
                    lines[index] = (lines[index][0], lines[index][1], change.quantity or 0)
        for _, variant_id, quantity in lines:
            variant = self._variants[variant_id][1]
            if quantity > MAX_LINE_QUANTITY:
                raise CartRefusedError(f"At most {MAX_LINE_QUANTITY} of one item can be in a cart.")
            if quantity > variant.quantity:
                raise CartRefusedError("There is not enough stock for that.")
        if len(lines) > MAX_CART_LINES:
            raise CartRefusedError("The cart is full.")
        self._carts[cart_id] = lines
        return self._view(cart_id)

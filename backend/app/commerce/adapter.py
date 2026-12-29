"""The contract every store integration must follow.

The agent's tools call only this interface. The mock store implements it now; the
Shopify adapter (Phase 4) and later platforms implement the same one.
"""

import functools
import logging
from collections.abc import Mapping
from enum import StrEnum
from typing import Protocol, runtime_checkable

from app.commerce.models import (
    Cart,
    CartChange,
    InventoryInfo,
    Order,
    Product,
    SearchCriteria,
    SearchResult,
)


logger = logging.getLogger(__name__)


class Capability(StrEnum):
    """Things a store platform can do. An adapter lists the ones it supports; anything not listed is
    UNSUPPORTED, so no tool ever assumes a platform can do something it cannot (Scope V2 5.9).

    The first group exists today. The second group is planned for Phase 9 and listed here so the
    names are settled: no adapter declares them yet.
    """

    PRODUCT_SEARCH = "product_search"
    PRODUCT_DETAILS = "product_details"  # including variants (sizes, colours)
    INVENTORY = "inventory"  # whether a product or variant is in stock
    EXACT_STOCK_QUANTITIES = "exact_stock_quantities"  # how many are left, not only in or out of stock
    PRICE_SORTING = "price_sorting"  # the platform can order search results by price
    # --- Phase 9: no adapter declares these until its step is built (docs/PHASE9_DESIGN.md) ---
    ORDER_LOOKUP = "order_lookup"
    SHIPMENT_TRACKING = "shipment_tracking"
    CART_READ = "cart_read"
    CART_WRITE = "cart_write"
    RETURN_ELIGIBILITY = "return_eligibility"


_CAPABILITY_WORDS = {
    Capability.PRODUCT_SEARCH: "searching products",
    Capability.PRODUCT_DETAILS: "showing product details",
    Capability.INVENTORY: "checking stock",
    Capability.EXACT_STOCK_QUANTITIES: "giving exact stock numbers",
    Capability.PRICE_SORTING: "sorting by price",
    Capability.ORDER_LOOKUP: "looking up orders",
    Capability.SHIPMENT_TRACKING: "tracking shipments",
    Capability.CART_READ: "reading a cart",
    Capability.CART_WRITE: "changing a cart",
    Capability.RETURN_ELIGIBILITY: "checking return eligibility",
}


class CommerceError(Exception):
    """Base class for store failures. Messages must be safe to show (no secrets)."""


class CartRefusedError(CommerceError):
    """The store refused a cart change for a reason the customer can act on (out of stock, too many, no such item).
    The message is safe to show and the AI may repeat it."""


class CartNotFoundError(CartRefusedError):
    """The store no longer holds this cart (it expired or was emptied elsewhere)."""


class UnsupportedCapabilityError(CommerceError):
    """The connected store platform cannot do this. Retrying will not help; say so plainly."""

    def __init__(self, capability: Capability) -> None:
        self.capability = capability
        super().__init__(
            f"This store platform does not support {_CAPABILITY_WORDS.get(capability, capability.value)}."
        )


class StoreNotConnectedError(CommerceError):
    """This project has no store connected."""


class StoreUnavailableError(CommerceError):
    """The store could not be reached, or answered with an error."""


class StoreAuthenticationError(StoreUnavailableError):
    """The store refused our credentials (revoked or wrong token). The merchant must
    reconnect the store; retrying will not help."""


def reads_store(method):
    """For adapter methods: an answer of the wrong shape is a store failure like any other, not a crash (D-101)."""

    @functools.wraps(method)
    def read(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (AttributeError, IndexError, KeyError, OverflowError, TypeError, ValueError) as error:
            logger.exception("a store answer could not be read (%s)", method.__name__)
            raise StoreUnavailableError("The store returned an unreadable answer.") from error

    return read


@runtime_checkable
class CommerceAdapter(Protocol):
    @property
    def capabilities(self) -> frozenset[Capability]:
        """What this platform supports. Tools check it before calling the matching operation."""
        ...

    def search_products(self, criteria: SearchCriteria) -> SearchResult:
        """Find products. Never raises for 'no results': returns an empty list."""
        ...

    def get_product(self, product_id: str) -> Product | None:
        """Full details, or None if this store has no such product."""
        ...

    def check_inventory(
        self, product_id: str, options: Mapping[str, str] | None = None
    ) -> InventoryInfo | None:
        """Stock for a product, optionally only for variants matching `options`
        (such as {"size": "M"}). None if this store has no such product."""
        ...


@runtime_checkable
class OrderAdapter(Protocol):
    """Implemented only by platforms that declare ORDER_LOOKUP (Phase 9, docs/PHASE9_DESIGN.md section 3)."""

    def find_order(self, order_number: str, contact: str) -> Order | None:
        """The order, but ONLY if `contact` (an email or a phone number) is the one on the order.

        None for an unknown order, a wrong contact and an order of another store alike: the caller must not be able to tell
        which. The contact is used to check ownership and never appears in the result. `shipments` is filled only when
        the platform declares SHIPMENT_TRACKING.
        """
        ...

    def get_order(self, order_number: str) -> Order | None:
        """The order by number ALONE. Only for code that already proved ownership earlier (a pending action being
        confirmed); never reachable from a tool argument. None if the order no longer exists."""
        ...


@runtime_checkable
class CartReader(Protocol):
    """Implemented by platforms that declare CART_READ."""

    def get_cart(self, cart_id: str) -> Cart | None:
        """The cart as the store holds it now, or None if there is no such cart."""
        ...


@runtime_checkable
class CartWriter(CartReader, Protocol):
    """Implemented by platforms that declare CART_WRITE (which requires CART_READ)."""

    def create_cart(self, changes: list[CartChange]) -> Cart:
        """A new cart holding the given "add" changes. Raises CommerceError if the store refuses."""
        ...

    def change_cart(self, cart_id: str, changes: list[CartChange]) -> Cart:
        """Apply the changes and return the cart as the store NOW holds it (read back, never assumed).
        Raises CommerceError if the cart does not exist or the store refuses; nothing is half-applied unless the platform
        itself cannot avoid it, in which case the returned cart still shows the truth."""
        ...


# A capability that only makes sense together with another one. Checked by `capability_problems` and by the shared tests.
CAPABILITY_REQUIRES: dict[Capability, Capability] = {
    Capability.EXACT_STOCK_QUANTITIES: Capability.INVENTORY,
    Capability.SHIPMENT_TRACKING: Capability.ORDER_LOOKUP,
    Capability.RETURN_ELIGIBILITY: Capability.ORDER_LOOKUP,
    Capability.CART_WRITE: Capability.CART_READ,
}

# The protocol an adapter must implement for each capability that needs methods beyond the three product ones.
CAPABILITY_PROTOCOLS: dict[Capability, type] = {
    Capability.ORDER_LOOKUP: OrderAdapter,
    Capability.CART_READ: CartReader,
    Capability.CART_WRITE: CartWriter,
}


def capability_problems(adapter: object) -> list[str]:
    """Why this adapter's declaration cannot be trusted (an empty list means it is consistent).

    Catches: declaring a capability without the methods for it, declaring one without the capability it depends on, and
    implementing order or cart methods without declaring them (which would make them silently unused).
    """
    declared = getattr(adapter, "capabilities", None)
    if not isinstance(declared, frozenset) or not all(isinstance(c, Capability) for c in declared):
        return ["capabilities must be a frozenset of Capability values"]
    problems = []
    for capability, needed in CAPABILITY_REQUIRES.items():
        if capability in declared and needed not in declared:
            problems.append(f"{capability.value} needs {needed.value}")
    for capability, protocol in CAPABILITY_PROTOCOLS.items():
        has_methods = isinstance(adapter, protocol)
        if capability in declared and not has_methods:
            problems.append(f"{capability.value} is declared but the methods are missing")
        if capability not in declared and has_methods:
            problems.append(f"the methods for {capability.value} exist but it is not declared")
    return problems


def supports(adapter: CommerceAdapter, capability: Capability) -> bool:
    """True if the adapter DECLARES the capability. An adapter that declares nothing supports nothing."""
    declared = getattr(adapter, "capabilities", None)
    return declared is not None and capability in declared


def require_capability(adapter: CommerceAdapter, capability: Capability) -> None:
    """Raise UnsupportedCapabilityError unless the adapter declares the capability."""
    if not supports(adapter, capability):
        raise UnsupportedCapabilityError(capability)


def order_adapter(adapter: CommerceAdapter) -> OrderAdapter:
    """The adapter as an OrderAdapter, or UnsupportedCapabilityError. Tools use this, never a bare method call."""
    require_capability(adapter, Capability.ORDER_LOOKUP)
    if not isinstance(adapter, OrderAdapter):
        raise UnsupportedCapabilityError(Capability.ORDER_LOOKUP)
    return adapter


def cart_reader(adapter: CommerceAdapter) -> CartReader:
    require_capability(adapter, Capability.CART_READ)
    if not isinstance(adapter, CartReader):
        raise UnsupportedCapabilityError(Capability.CART_READ)
    return adapter


def cart_writer(adapter: CommerceAdapter) -> CartWriter:
    require_capability(adapter, Capability.CART_WRITE)
    if not isinstance(adapter, CartWriter):
        raise UnsupportedCapabilityError(Capability.CART_WRITE)
    return adapter

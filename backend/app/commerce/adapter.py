"""The contract every store integration must follow.

The agent's tools call only this interface. The mock store implements it now; the
Shopify adapter (Phase 4) and later platforms implement the same one.
"""

from collections.abc import Mapping
from enum import StrEnum
from typing import Protocol, runtime_checkable

from app.commerce.models import InventoryInfo, Product, SearchCriteria, SearchResult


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
    # --- planned (Phase 9) ---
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


def supports(adapter: CommerceAdapter, capability: Capability) -> bool:
    """True if the adapter DECLARES the capability. An adapter that declares nothing supports nothing."""
    declared = getattr(adapter, "capabilities", None)
    return declared is not None and capability in declared


def require_capability(adapter: CommerceAdapter, capability: Capability) -> None:
    """Raise UnsupportedCapabilityError unless the adapter declares the capability."""
    if not supports(adapter, capability):
        raise UnsupportedCapabilityError(capability)

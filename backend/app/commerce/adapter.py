"""The contract every store integration must follow.

The agent's tools call only this interface. The mock store implements it now; the
Shopify adapter (Phase 4) and later platforms implement the same one.
"""

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from app.commerce.models import InventoryInfo, Product, SearchCriteria, SearchResult


class CommerceError(Exception):
    """Base class for store failures. Messages must be safe to show (no secrets)."""


class StoreNotConnectedError(CommerceError):
    """This project has no store connected."""


class StoreUnavailableError(CommerceError):
    """The store could not be reached, or answered with an error."""


class StoreAuthenticationError(StoreUnavailableError):
    """The store refused our credentials (revoked or wrong token). The merchant must
    reconnect the store; retrying will not help."""


@runtime_checkable
class CommerceAdapter(Protocol):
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

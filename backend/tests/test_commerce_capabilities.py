"""Plan task 4.12 (Scope V2 5.9): a store platform says what it supports, and tools never assume more."""

import json
import uuid

import pytest

from app.commerce.adapter import (
    Capability,
    CommerceAdapter,
    UnsupportedCapabilityError,
    require_capability,
    supports,
)
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_store import MockCommerceAdapter
from app.models import DEFAULT_PROJECT_ID
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.schemas import ErrorCode

TODAY = {
    Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS, Capability.INVENTORY, Capability.PRICE_SORTING,
}


class LimitedStore(MockCommerceAdapter):
    """A platform that supports only what `allowed` lists (to test the tools' reactions)."""

    def __init__(self, allowed):
        super().__init__(DEFAULT_CATALOGUE)
        self._allowed = frozenset(allowed)

    @property
    def capabilities(self):
        return self._allowed


class SilentStore(MockCommerceAdapter):
    """An adapter that declares nothing at all."""

    @property
    def capabilities(self):  # type: ignore[override]
        raise AttributeError("no declaration")


def context_for(adapter) -> ToolContext:
    return ToolContext(
        project_id=DEFAULT_PROJECT_ID,
        allowed_tools=frozenset(default_registry.names),
        commerce_resolver=lambda project_id: adapter,
    )


def run(adapter, tool, arguments):
    return execute_tool(default_registry, tool, json.dumps(arguments), context_for(adapter)).result


# --- what the adapters declare ---


def test_the_mock_store_declares_what_it_can_do():
    assert MockCommerceAdapter(DEFAULT_CATALOGUE).capabilities == frozenset(TODAY)


def test_the_mock_store_adds_exact_stock_only_when_quantities_are_shown():
    shown = MockCommerceAdapter(DEFAULT_CATALOGUE, expose_quantities=True).capabilities
    assert shown == frozenset(TODAY | {Capability.EXACT_STOCK_QUANTITIES})


def test_no_adapter_claims_a_phase_nine_capability_yet():
    planned = {Capability.ORDER_LOOKUP, Capability.SHIPMENT_TRACKING, Capability.CART_READ, Capability.CART_WRITE, Capability.RETURN_ELIGIBILITY}
    assert not planned & MockCommerceAdapter(DEFAULT_CATALOGUE, expose_quantities=True).capabilities


def test_the_adapters_still_follow_the_contract():
    assert isinstance(MockCommerceAdapter(DEFAULT_CATALOGUE), CommerceAdapter)


def test_the_shopify_adapter_declares_its_capabilities():
    from shopify_helpers import FakeShopify, make_client  # the helpers the other Shopify tests use

    from app.commerce.shopify.adapter import ShopifyCommerceAdapter

    fake = FakeShopify()
    plain = ShopifyCommerceAdapter(make_client(fake))
    assert plain.capabilities == frozenset(TODAY | {Capability.CART_READ, Capability.CART_WRITE}) and isinstance(plain, CommerceAdapter)
    open_shop = ShopifyCommerceAdapter(make_client(fake), expose_quantities=True)
    assert Capability.EXACT_STOCK_QUANTITIES in open_shop.capabilities
    open_shop._inventory_allowed = False  # learned from a store whose token cannot read stock
    assert Capability.EXACT_STOCK_QUANTITIES not in open_shop.capabilities


# --- the helpers ---


def test_supports_and_require():
    store = LimitedStore({Capability.PRODUCT_SEARCH})
    assert supports(store, Capability.PRODUCT_SEARCH) and not supports(store, Capability.INVENTORY)
    require_capability(store, Capability.PRODUCT_SEARCH)
    with pytest.raises(UnsupportedCapabilityError) as caught:
        require_capability(store, Capability.INVENTORY)
    assert caught.value.capability is Capability.INVENTORY
    assert "checking stock" in str(caught.value)


def test_an_adapter_that_declares_nothing_supports_nothing():
    assert supports(SilentStore(DEFAULT_CATALOGUE), Capability.PRODUCT_SEARCH) is False


@pytest.mark.parametrize("capability", list(Capability))
def test_every_capability_has_a_plain_sentence(capability):
    message = str(UnsupportedCapabilityError(capability))
    assert message.startswith("This store platform does not support ") and "_" not in message


# --- what the tools do ---


def test_checking_stock_on_a_platform_that_cannot_says_so_clearly():
    store = LimitedStore({Capability.PRODUCT_SEARCH, Capability.PRODUCT_DETAILS})
    result = run(store, "check_inventory", {"product_id": DEFAULT_CATALOGUE[0].id})
    assert result.ok is False
    assert result.error.code is ErrorCode.UNSUPPORTED
    assert result.error.message == "This store platform does not support checking stock."


def test_product_details_on_a_platform_that_cannot_says_so():
    store = LimitedStore({Capability.PRODUCT_SEARCH})
    result = run(store, "get_product_details", {"product_id": DEFAULT_CATALOGUE[0].id})
    assert result.error.code is ErrorCode.UNSUPPORTED and "product details" in result.error.message


def test_searching_on_a_platform_that_cannot_says_so():
    result = run(LimitedStore(set()), "search_products", {"query": "shoes"})
    assert result.error.code is ErrorCode.UNSUPPORTED and "searching products" in result.error.message


def test_an_undeclared_platform_is_refused_not_trusted():
    result = run(SilentStore(DEFAULT_CATALOGUE), "search_products", {"query": "shoes"})
    assert result.error.code is ErrorCode.UNSUPPORTED


def test_a_platform_that_cannot_sort_by_price_still_searches_and_says_so():
    store = LimitedStore({Capability.PRODUCT_SEARCH})
    result = run(store, "search_products", {"query": "shoes", "sort": "price_asc"})
    assert result.ok is True and result.data["products"]
    assert "cannot sort by price" in result.data["note"] and "Do not call any of them the cheapest" in result.data["note"]


def test_sorting_by_price_is_not_blocked_where_it_is_supported():
    result = run(MockCommerceAdapter(DEFAULT_CATALOGUE), "search_products", {"query": "shoes", "sort": "price_asc"})
    assert result.ok is True and "cannot sort" not in result.data.get("note", "")
    prices = [p["price_from_minor"] for p in result.data["products"]]
    assert prices == sorted(prices)


def test_the_error_is_a_new_distinct_code_and_the_message_is_safe():
    assert ErrorCode.UNSUPPORTED.value == "unsupported"
    result = run(LimitedStore(set()), "check_inventory", {"product_id": "x"})
    assert "Traceback" not in result.error.message and "adapter" not in result.error.message.lower()


def test_supported_operations_still_work_exactly_as_before():
    store = MockCommerceAdapter(DEFAULT_CATALOGUE)
    assert run(store, "search_products", {"query": "shoes"}).ok
    assert run(store, "get_product_details", {"product_id": DEFAULT_CATALOGUE[0].id}).ok
    assert run(store, "check_inventory", {"product_id": DEFAULT_CATALOGUE[0].id}).ok

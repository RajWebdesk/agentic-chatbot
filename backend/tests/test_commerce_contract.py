"""Phase 9, step 1 (tasks 9.1 and 9.4): the contract EVERY store adapter must pass, whatever platform it talks to.

Add a new adapter (BigCommerce, Magento ...) to `ADAPTERS` and it is held to the same rules: its capability declaration is
consistent, an unsupported operation answers "this store cannot do that" (never an error and never a guess), and the order
and cart operations it does support never leak the customer's contact details and never confirm anything it did not read back.
"""

import pytest

from app.commerce.adapter import (
    CAPABILITY_REQUIRES,
    Capability,
    CommerceAdapter,
    UnsupportedCapabilityError,
    capability_problems,
    cart_reader,
    cart_writer,
    order_adapter,
    require_capability,
)
from app.commerce.contact import contact_matches, normalize_order_number
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import DEMO_ORDERS, MockFullAdapter
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.models import Cart, CartChange, Order
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.commerce.shopify.adapter import ShopifyOrdersAdapter
from tests.shopify_helpers import FakeShopify, make_admin_client, make_client

ORDER = DEMO_ORDERS[0]
PERSONAL_FIELD_WORDS = ("email", "phone", "address", "street", "postcode", "zip", "card", "name_of", "customer", "billing", "shipping_address")


def make_shopify() -> ShopifyCommerceAdapter:
    return ShopifyCommerceAdapter(make_client(FakeShopify().with_catalogue()))


def make_shopify_with_orders() -> ShopifyOrdersAdapter:
    return ShopifyOrdersAdapter(make_client(FakeShopify().with_catalogue()), make_admin_client())


def make_bigcommerce():
    from app.commerce.bigcommerce.adapter import BigCommerceAdapter
    from tests.bigcommerce_helpers import make_client as bc_client

    return BigCommerceAdapter(bc_client())


def make_magento():
    from app.commerce.magento.adapter import MagentoAdapter
    from tests.magento_helpers import make_client as mg_client

    return MagentoAdapter(mg_client())


ADAPTERS = {
    "magento": make_magento,
    "bigcommerce": make_bigcommerce,
    "shopify-with-orders": make_shopify_with_orders,
    "mock-products-only": lambda: MockCommerceAdapter(DEFAULT_CATALOGUE),
    "mock-full": lambda: MockFullAdapter(DEFAULT_CATALOGUE),
    "shopify": make_shopify,
}


@pytest.fixture(params=list(ADAPTERS))
def adapter(request):
    return ADAPTERS[request.param]()


def declares(adapter, capability) -> bool:
    return capability in adapter.capabilities


# ---------------------------------------------------------------- every adapter


def test_it_follows_the_product_contract(adapter):
    assert isinstance(adapter, CommerceAdapter)


def test_the_declaration_is_consistent(adapter):
    assert capability_problems(adapter) == []


def test_every_capability_that_needs_another_has_it(adapter):
    for capability, needed in CAPABILITY_REQUIRES.items():
        assert not declares(adapter, capability) or declares(adapter, needed)


def test_what_is_not_declared_answers_plainly_not_with_an_error_or_a_guess(adapter):
    getters = {
        Capability.ORDER_LOOKUP: order_adapter,
        Capability.CART_READ: cart_reader,
        Capability.CART_WRITE: cart_writer,
    }
    for capability, get in getters.items():
        if declares(adapter, capability):
            get(adapter)  # allowed
        else:
            with pytest.raises(UnsupportedCapabilityError) as raised:
                get(adapter)
            assert "does not support" in str(raised.value)
            assert raised.value.capability == capability
    for capability in (Capability.SHIPMENT_TRACKING, Capability.RETURN_ELIGIBILITY):
        if not declares(adapter, capability):
            with pytest.raises(UnsupportedCapabilityError):
                require_capability(adapter, capability)


# ---------------------------------------------------------------- orders


def test_the_right_contact_finds_the_order_and_a_wrong_one_finds_nothing(adapter):
    if not declares(adapter, Capability.ORDER_LOOKUP):
        pytest.skip("no order lookup on this platform")
    orders = order_adapter(adapter)
    for contact in (ORDER.email, ORDER.email.upper(), f"  {ORDER.email} ", ORDER.phone, "9000000001", "+919000000001"):
        found = orders.find_order("1001", contact)
        assert found is not None and found.number == "1001", contact
    assert orders.find_order("#1001", ORDER.email) is not None  # the leading # is allowed
    for number, contact in [("1001", "someone.else@example.test"), ("1001", ""), ("1001", "1234567"), ("9999", ORDER.email), ("", ORDER.email), ("1001", DEMO_ORDERS[1].email)]:
        assert orders.find_order(number, contact) is None, (number, contact)


def test_no_order_shape_can_carry_personal_details():
    for model in (Order,):
        names = set(model.model_fields) | set(model.model_computed_fields)
        assert not [n for n in names if any(word in n.lower() for word in PERSONAL_FIELD_WORDS)], names
    # and nothing nested inside an order can either
    from app.commerce.models import OrderLine, Shipment

    for model in (OrderLine, Shipment):
        assert not [n for n in model.model_fields if any(word in n.lower() for word in PERSONAL_FIELD_WORDS)]


def test_an_order_answer_never_contains_the_contact_details(adapter):
    if not declares(adapter, Capability.ORDER_LOOKUP):
        pytest.skip("no order lookup on this platform")
    text = order_adapter(adapter).find_order("1001", ORDER.email).model_dump_json()
    assert ORDER.email not in text and "90000" not in text


def test_shipments_appear_only_where_tracking_is_declared(adapter):
    if not declares(adapter, Capability.ORDER_LOOKUP):
        pytest.skip("no order lookup on this platform")
    order = order_adapter(adapter).find_order("1001", ORDER.email)
    if not declares(adapter, Capability.SHIPMENT_TRACKING):
        assert order.shipments == []
    else:
        assert order.shipments and order.shipments[0].tracking_number
        assert all(s.tracking_url is None or s.tracking_url.startswith("https://") for s in order.shipments)  # a link only if the platform has one


def test_an_order_cannot_be_copied_into_another_stores_lookup():
    other = MockFullAdapter(DEFAULT_CATALOGUE, orders=[])
    assert other.find_order("1001", ORDER.email) is None  # each adapter has only its own orders


# ---------------------------------------------------------------- carts


def first_variant(adapter, in_stock=True):
    for summary in adapter.search_products(__import__("app.commerce.models", fromlist=["SearchCriteria"]).SearchCriteria(limit=10)).products:
        product = adapter.get_product(summary.id)
        for variant in product.variants:
            if variant.in_stock == in_stock:
                return variant
    raise AssertionError("no such variant in the test catalogue")


def test_a_cart_is_created_changed_and_read_back_as_the_store_holds_it(adapter):
    if not declares(adapter, Capability.CART_WRITE):
        pytest.skip("no cart changes on this platform")
    carts = cart_writer(adapter)
    variant = first_variant(adapter)
    cart = carts.create_cart([CartChange(op="add", variant_id=variant.id, quantity=2)])
    assert isinstance(cart, Cart) and cart.total_quantity == 2
    assert cart.subtotal_minor == 2 * variant.price_minor and isinstance(cart.subtotal_minor, int)
    assert cart.checkout_url and cart.checkout_url.startswith("https://")
    line = cart.lines[0].line_id
    assert carts.change_cart(cart.id, [CartChange(op="set_quantity", line_id=line, quantity=3)]).total_quantity == 3
    assert carts.get_cart(cart.id).total_quantity == 3  # reading again gives the same truth
    emptied = carts.change_cart(cart.id, [CartChange(op="remove", line_id=line)])
    assert emptied.lines == [] and emptied.checkout_url is None


def test_a_refused_change_leaves_the_cart_exactly_as_it_was(adapter):
    if not declares(adapter, Capability.CART_WRITE):
        pytest.skip("no cart changes on this platform")
    carts = cart_writer(adapter)
    variant = first_variant(adapter)
    cart = carts.create_cart([CartChange(op="add", variant_id=variant.id, quantity=1)])
    bad = [CartChange(op="add", variant_id=variant.id, quantity=1), CartChange(op="add", variant_id="no-such-variant", quantity=1)]
    from app.commerce.adapter import CommerceError

    with pytest.raises(CommerceError):
        carts.change_cart(cart.id, bad)
    assert carts.get_cart(cart.id) == cart  # the valid half was not applied either


def test_an_unknown_cart_is_none_to_read_and_an_error_to_change(adapter):
    if not declares(adapter, Capability.CART_WRITE):
        pytest.skip("no cart changes on this platform")
    from app.commerce.adapter import CommerceError

    assert cart_reader(adapter).get_cart("does-not-exist") is None
    with pytest.raises(CommerceError):
        cart_writer(adapter).change_cart("does-not-exist", [CartChange(op="remove", line_id="x")])


def test_out_of_stock_and_oversized_requests_are_refused(adapter):
    if not declares(adapter, Capability.CART_WRITE):
        pytest.skip("no cart changes on this platform")
    from app.commerce.adapter import CommerceError

    sold_out = first_variant(adapter, in_stock=False)
    with pytest.raises(CommerceError):
        cart_writer(adapter).create_cart([CartChange(op="add", variant_id=sold_out.id, quantity=1)])
    with pytest.raises(Exception):
        CartChange(op="add", variant_id="v", quantity=10_000)  # refused before any platform is asked


# ---------------------------------------------------------------- the models and the contact check


@pytest.mark.parametrize(
    "fields",
    [
        {"op": "add"},
        {"op": "add", "variant_id": "v"},
        {"op": "add", "variant_id": "v", "quantity": 1, "line_id": "l"},
        {"op": "set_quantity", "line_id": "l"},
        {"op": "set_quantity", "variant_id": "v", "quantity": 1},
        {"op": "remove"},
        {"op": "remove", "line_id": "l", "quantity": 1},
        {"op": "add", "variant_id": "v", "quantity": 0},
        {"op": "launch", "variant_id": "v", "quantity": 1},
        {"op": "add", "variant_id": "v", "quantity": 1, "price": 1},
    ],
)
def test_a_malformed_cart_change_is_refused(fields):
    with pytest.raises(Exception):
        CartChange(**fields)


def test_only_web_addresses_survive_in_tracking_and_checkout_links():
    from app.commerce.models import Cart, Shipment

    assert Shipment(tracking_url="javascript:alert(1)").tracking_url is None
    assert Shipment(tracking_url="https://t.example.test/1").tracking_url == "https://t.example.test/1"
    assert Cart(id="c", currency="INR", lines=[], checkout_url="data:text/html,x").checkout_url is None


@pytest.mark.parametrize(
    ("given", "email", "phone", "expected"),
    [
        ("A@B.test", "a@b.test", None, True),
        (" a@b.test ", "A@B.TEST", None, True),
        ("a@b.test", "c@b.test", "123", False),
        ("a@b.test", None, "9000000001", False),
        ("+91 90000-00001", None, "9000000001", True),
        ("9000000001", None, "+91 90000 00001", True),
        ("123456", None, "9000000001", False),  # too few digits never matches
        ("", "a@b.test", "9000000001", False),
        ("a@b.test", "", "", False),
        ("9000000002", None, "9000000001", False),
    ],
)
def test_contact_matching(given, email, phone, expected):
    assert contact_matches(given, email, phone) is expected


def test_order_numbers_are_compared_without_the_hash_and_spaces():
    assert normalize_order_number("  #1001 ") == "1001" == normalize_order_number("1001")


# ---------------------------------------------------------------- the suite itself catches bad adapters


class ClaimsTooMuch(MockCommerceAdapter):
    @property
    def capabilities(self):
        return super().capabilities | {Capability.ORDER_LOOKUP, Capability.CART_WRITE}  # no methods, no CART_READ


class HidesWhatItCan(MockFullAdapter):
    @property
    def capabilities(self):
        return MockCommerceAdapter.capabilities.fget(self)  # has the order and cart methods but declares none of them


class DependsOnMissing(MockFullAdapter):
    @property
    def capabilities(self):
        return frozenset({Capability.PRODUCT_SEARCH, Capability.SHIPMENT_TRACKING})


def test_the_checks_notice_an_adapter_that_claims_too_much_or_too_little():
    assert any("methods are missing" in p for p in capability_problems(ClaimsTooMuch(DEFAULT_CATALOGUE)))
    assert any("needs cart_read" in p for p in capability_problems(ClaimsTooMuch(DEFAULT_CATALOGUE)))
    assert any("not declared" in p for p in capability_problems(HidesWhatItCan(DEFAULT_CATALOGUE)))
    assert any("needs order_lookup" in p for p in capability_problems(DependsOnMissing(DEFAULT_CATALOGUE)))


def test_an_adapter_with_no_declaration_at_all_is_reported_not_crashed():
    class Silent:
        pass

    assert capability_problems(Silent())
    with pytest.raises(UnsupportedCapabilityError):
        order_adapter(Silent())

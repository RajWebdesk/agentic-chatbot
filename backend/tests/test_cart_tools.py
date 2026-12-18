"""Phase 9, step 3 (task 9.8; D-085): the cart tools, the cart-to-visitor binding, and the Shopify cart adapter."""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.carts import CartStore
from app.commerce.adapter import CartNotFoundError, CartRefusedError
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import MockFullAdapter
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.models import CartChange, SearchCriteria
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.db import engine
from app.models import VisitorCart
from app.projects import create_project
from app.sessions import create_session
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.permissions import ALL_TOOL_NAMES, CART_TOOL_NAMES
from app.tools.schemas import ErrorCode
from tests.shopify_helpers import FakeShopify, make_client


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


def make_context(db, adapter, project=None, session=None):
    project = project or create_project(db, f"Cart Shop {uuid.uuid4().hex[:6]}")
    session = session or create_session(db, project.id, "https://cart-shop.example.test")[0]
    db.commit()

    @contextmanager
    def scope():
        yield db
        db.commit()

    context = ToolContext(
        project_id=project.id,
        allowed_tools=frozenset(default_registry.names),
        commerce_resolver=lambda project_id: adapter,
        session_id=session.id,
        carts=CartStore(scope),
    )
    return context, project, session


def a_variant(adapter):
    for summary in adapter.search_products(SearchCriteria(limit=10)).products:
        for variant in adapter.get_product(summary.id).variants:
            if variant.in_stock:
                return variant
    raise AssertionError


def add(context, variant, quantity=1):
    return execute_tool(default_registry, "change_cart", {"changes": [{"op": "add", "variant_id": variant.id, "quantity": quantity}]}, context)


def show(context):
    return execute_tool(default_registry, "get_cart", {}, context)


# ---------------------------------------------------------------- the tools


def test_an_empty_cart_says_so_and_the_first_add_starts_one(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, project, session = make_context(db, adapter)
    assert show(context).result.data["cart"] is None
    done = add(context, a_variant(adapter), 2)
    assert done.result.ok
    cart = done.result.data["cart"]
    assert cart["total_quantity"] == 2 and cart["lines"][0]["line"] == 1 and cart["checkout_url"].startswith("https://")
    assert db.scalar(select(VisitorCart.cart_id).where(VisitorCart.session_id == session.id)) is not None
    assert show(context).result.data["cart"]["total_quantity"] == 2


def test_the_cart_id_and_line_ids_never_reach_the_ai(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, _, session = make_context(db, adapter)
    result = add(context, a_variant(adapter))
    cart_id = db.scalar(select(VisitorCart.cart_id).where(VisitorCart.session_id == session.id))
    real = adapter.get_cart(cart_id)
    # The checkout link is the customer's own and legitimately contains the cart key; nothing else may.
    visible = {**result.result.data["cart"], "checkout_url": None}
    text = json.dumps(visible, ensure_ascii=False)
    assert result.result.data["cart"]["checkout_url"].startswith("https://") and cart_id not in text and real.lines[0].line_id not in text and '"id"' not in text
    assert "cart_id" not in json.dumps(result.arguments)


def test_lines_are_changed_and_removed_by_number(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, *_ = make_context(db, adapter)
    add(context, a_variant(adapter), 1)
    changed = execute_tool(default_registry, "change_cart", {"changes": [{"op": "set_quantity", "line": 1, "quantity": 3}]}, context)
    assert changed.result.data["cart"]["total_quantity"] == 3
    removed = execute_tool(default_registry, "change_cart", {"changes": [{"op": "remove", "line": 1}]}, context)
    assert removed.result.ok and removed.result.data["cart"] is None


def test_a_line_that_does_not_exist_is_a_plain_not_found(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, *_ = make_context(db, adapter)
    empty = execute_tool(default_registry, "change_cart", {"changes": [{"op": "remove", "line": 1}]}, context)
    assert empty.result.error.code == ErrorCode.NOT_FOUND
    add(context, a_variant(adapter))
    far = execute_tool(default_registry, "change_cart", {"changes": [{"op": "remove", "line": 5}]}, context)
    assert far.result.error.code == ErrorCode.NOT_FOUND and show(context).result.data["cart"]["total_quantity"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"op": "add", "quantity": 1},
        {"op": "add", "variant_id": "x"},
        {"op": "add", "variant_id": "x", "quantity": 1, "line": 1},
        {"op": "set_quantity", "line": 1},
        {"op": "remove", "line": 1, "quantity": 2},
        {"op": "add", "variant_id": "x", "quantity": 21},
        {"op": "add", "variant_id": "x", "quantity": 0},
        {"op": "teleport", "line": 1},
        {"op": "remove", "line": 0},
    ],
)
def test_malformed_changes_are_refused_before_any_store_call(db, change):
    class Spy(MockFullAdapter):
        calls = 0

        def create_cart(self, changes):
            type(self).calls += 1
            return super().create_cart(changes)

    context, *_ = make_context(db, Spy(DEFAULT_CATALOGUE))
    result = execute_tool(default_registry, "change_cart", {"changes": [change]}, context)
    assert result.result.error.code == ErrorCode.INVALID_ARGUMENTS and Spy.calls == 0


def test_the_ai_cannot_name_a_cart_or_a_project(db):
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    for extra in ({"cart_id": "abc"}, {"project_id": str(uuid.uuid4())}, {"session_id": str(uuid.uuid4())}):
        assert execute_tool(default_registry, "get_cart", extra, context).result.error.code == ErrorCode.INVALID_ARGUMENTS
        bad = {"changes": [{"op": "remove", "line": 1}], **extra}
        assert execute_tool(default_registry, "change_cart", bad, context).result.error.code == ErrorCode.INVALID_ARGUMENTS


def test_the_stores_refusal_reaches_the_ai_in_plain_words(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, *_ = make_context(db, adapter)
    result = add(context, a_variant(adapter), 20)
    again = add(context, a_variant(adapter), 5)
    assert result.result.ok
    assert again.result.error.code == ErrorCode.REFUSED and "At most 20" in again.result.error.message
    assert show(context).result.data["cart"]["total_quantity"] == 20  # untouched


def test_two_visitors_never_share_a_cart(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    first, project, _ = make_context(db, adapter)
    second, *_ = make_context(db, adapter, project=project, session=create_session(db, project.id, "https://cart-shop.example.test")[0])
    add(first, a_variant(adapter), 2)
    assert show(second).result.data["cart"] is None
    assert execute_tool(default_registry, "change_cart", {"changes": [{"op": "remove", "line": 1}]}, second).result.error.code == ErrorCode.NOT_FOUND
    assert show(first).result.data["cart"]["total_quantity"] == 2


def test_a_cart_row_cannot_be_tied_to_a_session_of_another_project(db):
    from sqlalchemy.exc import IntegrityError

    one, two = create_project(db, "Cart One"), create_project(db, "Cart Two")
    session = create_session(db, one.id, "https://one.example.test")[0]
    db.commit()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(VisitorCart(session_id=session.id, project_id=two.id, cart_id="x"))
            db.flush()


def test_the_store_dropping_a_cart_starts_a_fresh_one(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, _, session = make_context(db, adapter)
    add(context, a_variant(adapter))
    adapter._carts.clear()  # the store forgot it (expired)
    assert show(context).result.data["cart"] is None
    assert db.scalar(select(VisitorCart).where(VisitorCart.session_id == session.id)) is None
    assert add(context, a_variant(adapter)).result.ok


def test_no_visitor_session_means_no_cart_changes(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, *_ = make_context(db, adapter)
    context = replace(context, session_id=None)
    assert show(context).result.data["cart"] is None
    assert add(context, a_variant(adapter)).result.error.code == ErrorCode.NOT_FOUND


def test_a_products_only_store_has_no_cart_and_says_so(db):
    context, *_ = make_context(db, MockCommerceAdapter(DEFAULT_CATALOGUE))
    assert show(context).result.error.code == ErrorCode.UNSUPPORTED
    result = execute_tool(default_registry, "change_cart", {"changes": [{"op": "remove", "line": 1}]}, context)
    assert result.result.error.code == ErrorCode.UNSUPPORTED


def test_the_cart_tools_are_a_separate_group_offered_by_capability():
    assert CART_TOOL_NAMES == {"get_cart", "change_cart"} and not CART_TOOL_NAMES & ALL_TOOL_NAMES
    names = {d["function"]["name"] for d in default_registry.definitions(ALL_TOOL_NAMES)}
    assert not CART_TOOL_NAMES & names


def test_the_note_forbids_taking_payment_and_final_totals(db):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    context, *_ = make_context(db, adapter)
    note = add(context, a_variant(adapter)).result.data["note"].lower()
    assert "cannot take payment" in note and "checkout_url" in note and "never what was merely asked" in note


def test_the_chat_offers_cart_tools_only_for_a_store_that_can_hold_carts(monkeypatch):
    from app.commerce import factory

    full = MockFullAdapter(DEFAULT_CATALOGUE)
    monkeypatch.setattr(factory, "get_commerce_adapter", lambda project_id, **kw: full)
    assert factory.project_store_has_carts(uuid.uuid4())
    monkeypatch.setattr(factory, "get_commerce_adapter", lambda project_id, **kw: MockCommerceAdapter(DEFAULT_CATALOGUE))
    assert not factory.project_store_has_carts(uuid.uuid4())

    def broken(project_id, **kw):
        raise CartRefusedError("x")  # any store trouble means "no carts", not a crash

    monkeypatch.setattr(factory, "get_commerce_adapter", broken)
    assert not factory.project_store_has_carts(uuid.uuid4())


# ---------------------------------------------------------------- the Shopify side


def shopify(fake=None):
    fake = fake or FakeShopify().with_catalogue()
    return ShopifyCommerceAdapter(make_client(fake)), fake


def mutations(fake):
    return [r for r in fake.requests if r["query"].lstrip().startswith("mutation")]


def test_shopify_checks_before_it_changes_anything():
    adapter, fake = shopify()
    for bad in (
        CartChange(op="add", variant_id="not-a-gid", quantity=1),
        CartChange(op="add", variant_id="gid://shopify/ProductVariant/99999", quantity=1),  # unknown to the store
        CartChange(op="add", variant_id="gid://shopify/ProductVariant/3", quantity=1),  # sold out
    ):
        with pytest.raises(CartRefusedError):
            adapter.create_cart([bad])
    assert mutations(fake) == []


def test_shopify_refuses_what_the_store_would_not_hold():
    adapter, fake = shopify()
    cart = adapter.create_cart([CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=20)])
    with pytest.raises(CartRefusedError, match="At most 20"):
        adapter.change_cart(cart.id, [CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=1)])
    with pytest.raises(CartRefusedError, match="not in the cart"):
        adapter.change_cart(cart.id, [CartChange(op="remove", line_id="gid://shopify/CartLine/other")])
    assert adapter.get_cart(cart.id).total_quantity == 20 and len(mutations(fake)) == 1


def test_a_store_side_refusal_is_reported_without_the_stores_own_words():
    adapter, fake = shopify()
    fake.refuse_next_cart_change = True
    with pytest.raises(CartRefusedError) as raised:
        adapter.create_cart([CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=1)])
    assert "stock" not in str(raised.value).lower()  # Shopify's message is never repeated


def test_adding_an_item_already_in_the_cart_makes_one_line():
    adapter, _ = shopify()
    cart = adapter.create_cart([CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=1)])
    cart = adapter.change_cart(cart.id, [CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=2)])
    assert len(cart.lines) == 1 and cart.lines[0].quantity == 3


def test_several_changes_in_one_request_all_apply_and_the_answer_is_the_stores():
    adapter, _ = shopify()
    cart = adapter.create_cart([CartChange(op="add", variant_id="gid://shopify/ProductVariant/1", quantity=2)])
    line = cart.lines[0].line_id
    cart = adapter.change_cart(cart.id, [
        CartChange(op="set_quantity", line_id=line, quantity=1),
        CartChange(op="add", variant_id="gid://shopify/ProductVariant/4", quantity=1),
    ])
    assert [(l.variant_id, l.quantity) for l in cart.lines] == [("gid://shopify/ProductVariant/1", 1), ("gid://shopify/ProductVariant/4", 1)]
    assert cart.subtotal_minor == 179900 + 149900 and cart.checkout_url.startswith("https://")


def test_a_cart_id_that_is_not_shopifys_is_never_sent_to_shopify():
    adapter, fake = shopify()
    assert adapter.get_cart("../../admin") is None and fake.requests == []
    with pytest.raises(CartNotFoundError):
        adapter.change_cart("../../admin", [CartChange(op="remove", line_id="x")])


def test_an_unreadable_cart_is_an_error_not_a_shorter_cart():
    from app.commerce.adapter import StoreUnavailableError
    from app.commerce.shopify.carts import map_cart

    node = {"id": "gid://shopify/Cart/c1?key=k", "cost": {"subtotalAmount": {"currencyCode": "INR"}},
            "lines": {"nodes": [{"id": "l", "quantity": 1, "cost": {}, "merchandise": {}}]}}
    with pytest.raises(StoreUnavailableError):
        map_cart(node)
    assert map_cart({**node, "lines": {"nodes": []}}).lines == []

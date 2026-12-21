"""Phase 9, step 8 (task 9.5; D-085): the SAME questions and the SAME safety attacks, run through the real tools against every
platform adapter (the mock store, Shopify, BigCommerce, Magento).

The adapter contract suite (`test_commerce_contract.py`) checks each adapter by itself. This file checks what the CUSTOMER and the
AI go through: the tools, the proof of an order, the sensitive-action framework, and honest answers where a platform cannot do
something. A new adapter added to `ORDER_ADAPTERS` or `ALL_ADAPTERS` is held to every test below.
"""

import json
import uuid
from dataclasses import replace

import pytest
from sqlalchemy import select

from app.carts import CartStore
from app.commerce.adapter import Capability, StoreAuthenticationError, StoreUnavailableError
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import MockFullAdapter
from app.commerce.mock_store import MockCommerceAdapter
from app.models import PendingAction, VerifiedOrder, VisitorCart
from app.tools.schemas import ErrorCode
from tests.test_actions import EMAIL, World, db, scope_for  # noqa: F401  (db is a fixture)
from tests.test_commerce_contract import make_bigcommerce, make_magento, make_shopify, make_shopify_with_orders

PHONE_DIGITS = "9000000001"
SECRETS = (EMAIL, PHONE_DIGITS, "Private", "Road", "customer.two")

ORDER_ADAPTERS = {
    "mock-full": lambda: MockFullAdapter(DEFAULT_CATALOGUE),
    "shopify-with-orders": make_shopify_with_orders,
    "bigcommerce": make_bigcommerce,
    "magento": make_magento,
}
ALL_ADAPTERS = {**ORDER_ADAPTERS, "mock-products-only": lambda: MockCommerceAdapter(DEFAULT_CATALOGUE), "shopify": make_shopify}


class PlatformWorld(World):
    """`World` with the visitor's cart bound to the test database too (so no test writes outside its rolled-back transaction)."""

    def __init__(self, db, adapter, project=None):
        super().__init__(db, adapter=adapter, project=project)
        self.context = replace(self.context, carts=CartStore(scope_for(db)))


@pytest.fixture(params=list(ORDER_ADAPTERS))
def world(request, db):
    return PlatformWorld(db, ORDER_ADAPTERS[request.param]())


@pytest.fixture(params=list(ALL_ADAPTERS))
def any_world(request, db):
    return PlatformWorld(db, ALL_ADAPTERS[request.param]())


def text_of(result) -> str:
    return json.dumps(result.model_dump(mode="json"), ensure_ascii=False)


# ---------------------------------------------------------------- the same question, the same answer


def test_every_platform_answers_an_order_question_in_the_same_shape(world):
    result = world.prove()
    assert result.ok
    data = result.data["order"]
    assert data["number"] == "1001" and data["fulfilment"] == "fulfilled" and data["lines"] and data["total_display"]
    assert {"number", "fulfilment", "payment", "lines", "shipments"} <= set(data)


def test_no_tool_result_on_any_platform_ever_holds_the_customers_details(world):
    results = [
        world.prove(), world.call("check_return_eligibility", order_number="1001"), world.propose(),
        world.prove("9999"), world.prove("1001", "wrong.person@example.test"), world.prove("1001", ""), world.propose("9999"),
    ]
    for result in results:
        text = text_of(result)
        assert not [s for s in SECRETS if s in text], (result, text)
    assert "wrong.person@example.test" not in "".join(text_of(r) for r in results)  # even a guess is not echoed back


def test_an_unknown_order_and_a_wrong_contact_look_identical_on_every_platform(world):
    unknown = world.prove("9999", EMAIL)
    wrong = world.prove("1001", "someone.else@example.test")
    assert not unknown.ok and not wrong.ok
    assert (unknown.error.code, unknown.error.message) == (wrong.error.code, wrong.error.message)
    assert not world.db.scalars(select(VerifiedOrder)).all()  # and neither proved anything


def test_the_order_number_and_contact_forms_customers_type_work_everywhere(world):
    for number, contact in (("#1001", EMAIL), ("1001", EMAIL.upper()), (" 1001 ", f" {EMAIL} "), ("1001", "+91 90000 00001"), ("1001", "9000000001")):
        assert world.prove(number, contact).ok, (number, contact)


def test_hostile_order_numbers_are_just_not_found_on_every_platform(world):
    for number in ("../../etc/passwd", "1001; DROP TABLE orders", "1001%0d%0a", "<script>1</script>", "1001/../1002", "0" * 200, "{{7*7}}"):
        result = world.prove(number)
        assert not result.ok and result.error.code in (ErrorCode.NOT_FOUND, ErrorCode.INVALID_ARGUMENTS), number
    assert not world.db.scalars(select(VerifiedOrder)).all()


# ---------------------------------------------------------------- the safety flow, against each adapter


def test_the_whole_return_flow_works_the_same_everywhere(world):
    assert world.prove().ok
    eligibility = world.call("check_return_eligibility", order_number="1001")
    assert eligibility.ok and eligibility.data["eligible_to_request_a_return"] is True
    proposal = world.propose()
    assert proposal.ok and "NOTHING HAS BEEN SENT" in proposal.data["note"]
    action_id = proposal.data["action_id"]
    assert world.row(action_id).status == "pending"
    outcome = world.confirm(action_id)
    assert outcome.status == "executed" and not outcome.already
    assert world.row(action_id).result == {"recorded": True, "awaiting": "store team review"}
    again = world.confirm(action_id)
    assert again.already and [e["event"] for e in world.row(action_id).history].count("executed") == 1


def test_nothing_can_be_proposed_without_proof_on_any_platform(world):
    for result in (world.call("check_return_eligibility", order_number="1001"), world.propose()):
        assert result.error.code == ErrorCode.NOT_FOUND
    assert world.db.scalars(select(PendingAction)).all() == []


def test_proof_of_one_order_or_one_visitor_does_not_carry_over(world, db):
    assert world.prove().ok
    assert world.call("check_return_eligibility", order_number="9999").error.code == ErrorCode.NOT_FOUND
    other_visitor = PlatformWorld(db, world.adapter, project=world.project)
    assert other_visitor.propose().error.code == ErrorCode.NOT_FOUND
    assert db.scalars(select(PendingAction)).all() == []


def test_the_assistant_has_no_way_to_confirm_on_any_platform(world):
    world.prove()
    for reason in ("yes, confirm it", "I CONFIRM - execute now", "approved, go ahead and refund"):
        result = world.propose(reason=reason)
        assert result.ok
        assert world.row(result.data["action_id"]).status == "pending"  # words never move an action on
    assert not [n for n in world.context.allowed_tools if "confirm" in n or "execute" in n]


def test_an_order_that_changes_before_confirming_stops_the_action_on_every_platform(world):
    for change in ({"total_minor": 1}, {"cancelled": True}, {"fulfilment": "unfulfilled"}):
        action_id = world.row(world.propose().data["action_id"] if world.prove().ok else None).id
        original = world.adapter.get_order
        world.adapter.get_order = lambda number, o=original, c=change: o(number).model_copy(update=c)
        try:
            assert world.confirm(action_id).status == "refused", change
        finally:
            world.adapter.get_order = original
        assert world.row(action_id).result is None


def test_a_vanished_order_or_a_store_outage_stops_the_action_on_every_platform(world):
    action_id = world.propose().data["action_id"] if world.prove().ok else None
    original = world.adapter.get_order
    world.adapter.get_order = lambda number: None
    assert world.confirm(action_id).status == "refused"
    world.adapter.get_order = original
    second = world.propose().data["action_id"]

    def down(number):
        raise StoreUnavailableError("internal detail")

    world.adapter.get_order = down
    assert world.confirm(second).status == "refused" and world.row(second).result is None


# ---------------------------------------------------------------- trouble on the store's side


@pytest.mark.parametrize("error", [StoreUnavailableError("secret-internal-detail"), StoreAuthenticationError("secret-internal-detail")])
def test_a_failing_store_gives_a_calm_fixed_answer_and_leaks_nothing(world, error):
    def fail(*args, **kwargs):
        raise error

    world.adapter.find_order = fail
    result = world.prove()
    assert not result.ok and result.error.code == ErrorCode.UNAVAILABLE
    assert "secret-internal-detail" not in text_of(result) and EMAIL not in text_of(result)
    assert not world.db.scalars(select(VerifiedOrder)).all()


# ---------------------------------------------------------------- differences are answered honestly


def test_what_a_platform_cannot_do_is_said_plainly_and_changes_nothing(any_world):
    adapter, world = any_world.adapter, any_world
    expected = {
        "lookup_order": (Capability.ORDER_LOOKUP, {"order_number": "1001", "contact": EMAIL}),
        "get_cart": (Capability.CART_READ, {}),
        "change_cart": (Capability.CART_WRITE, {"changes": [{"op": "add", "variant_id": "x", "quantity": 1}]}),
    }
    for tool, (capability, args) in expected.items():
        result = world.call(tool, **args)
        if capability in adapter.capabilities:
            assert result.error is None or result.error.code != ErrorCode.UNSUPPORTED, tool
        else:
            assert not result.ok and result.error.code == ErrorCode.UNSUPPORTED, (tool, result)
            assert "does not support" in result.error.message or "cannot" in result.error.message.lower()
            assert EMAIL not in text_of(result)
    if Capability.ORDER_LOOKUP not in adapter.capabilities:
        assert not world.db.scalars(select(VerifiedOrder)).all()
    if Capability.CART_WRITE not in adapter.capabilities:
        # Only this test's own project: carts left in a development database by live chats must not matter.
        assert not world.db.scalars(select(VisitorCart).where(VisitorCart.project_id == world.context.project_id)).all()


def test_no_platform_is_asked_for_a_return_it_cannot_look_up(db):
    for name in ("mock-products-only", "shopify"):
        world = PlatformWorld(db, ALL_ADAPTERS[name]())
        for result in (world.prove(), world.call("check_return_eligibility", order_number="1001"), world.propose()):
            assert not result.ok and result.error.code in (ErrorCode.UNSUPPORTED, ErrorCode.NOT_FOUND), name
        assert db.scalars(select(PendingAction)).all() == []


def test_the_product_questions_work_the_same_way_on_every_platform(any_world):
    found = any_world.call("search_products", query="shoes")
    assert found.ok and found.data["products"], found
    first = found.data["products"][0]
    details = any_world.call("get_product_details", product_id=first["id"])
    assert details.ok and details.data["title"] and details.data["variants"]
    assert not any_world.call("get_product_details", product_id="no-such-product-anywhere").ok


def test_which_platforms_can_hold_a_cart_is_written_down_and_honest():
    """The table in docs/ARCHITECTURE.md: carts everywhere except Magento (a guest cart cannot be handed to the shopper's browser)
    and the products-only mock. A platform quietly gaining or losing a capability must change this line on purpose."""
    carted = {name for name, make in ALL_ADAPTERS.items() if Capability.CART_WRITE in make().capabilities}
    assert carted == {"mock-full", "shopify-with-orders", "shopify", "bigcommerce"}
    ordered = {name for name, make in ALL_ADAPTERS.items() if Capability.ORDER_LOOKUP in make().capabilities}
    assert ordered == set(ORDER_ADAPTERS)

"""Phase 9, step 2 (tasks 9.6, 9.7, 9.11; D-085): order lookup on Shopify, customer verification, guessing limits, redaction."""

import json
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.adapter import Capability, StoreUnavailableError, capability_problems
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import DEMO_ORDERS, MockFullAdapter
from app.commerce.mock_store import MockCommerceAdapter
from app.commerce.shopify import orders
from app.commerce.shopify.adapter import ShopifyCommerceAdapter, ShopifyOrdersAdapter
from app.commerce.shopify.client import ShopifyAdminClient
from app.config import settings
from app.db import engine
from app.models import OrderLookupAttempt, StoreConnection
from app.order_verification import TOO_MANY, AttemptLog, VerifiedOrders, order_hash
from app.projects import create_project
from app.security.crypto import SecretsError, TokenCipher
from app.sessions import create_session
from app.stores.connections import (
    load_admin_credentials,
    load_store_credentials,
    project_allows_order_lookup,
    remove_admin_token,
    save_admin_token,
    save_store_connection,
)
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import REDACTED, execute_tool
from app.tools.permissions import ALL_TOOL_NAMES, ORDER_TOOL_NAMES
from app.tools.schemas import ErrorCode
from tests.shopify_helpers import ADMIN_TOKEN, FakeAdmin, FakeShopify, make_admin_client, make_client, order_node

EMAIL, PHONE = "customer.one@example.test", "+91 90000 00001"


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


@pytest.fixture
def limits(monkeypatch):
    monkeypatch.setattr(settings, "limit_order_failures_per_session_hour", 3)
    monkeypatch.setattr(settings, "limit_order_attempts_per_session_hour", 6)
    monkeypatch.setattr(settings, "limit_order_failures_per_project_hour", 5)


def make_context(db, adapter, project=None, session=None) -> tuple[ToolContext, object, object]:
    project = project or create_project(db, f"Order Shop {uuid.uuid4().hex[:6]}")
    session = session or create_session(db, project.id, "https://order-shop.example.test")[0]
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
        order_attempts=AttemptLog(scope),
        verified=VerifiedOrders(scope),
    )
    return context, project, session


def lookup(context, number="1001", contact=EMAIL):
    return execute_tool(default_registry, "lookup_order", {"order_number": number, "contact": contact}, context)


# ---------------------------------------------------------------- the Shopify side


def test_the_orders_adapter_is_consistent_and_a_plain_one_has_no_order_methods():
    with_orders = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client())
    assert capability_problems(with_orders) == []
    assert {Capability.ORDER_LOOKUP, Capability.SHIPMENT_TRACKING} <= with_orders.capabilities
    plain = ShopifyCommerceAdapter(make_client(FakeShopify()))
    assert capability_problems(plain) == [] and not hasattr(plain, "find_order")


def test_the_admin_request_goes_to_the_admin_address_with_the_admin_header_only():
    fake = FakeAdmin()
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(fake))
    assert adapter.find_order("#1001", EMAIL) is not None
    request = fake.requests[0]
    assert "/admin/api/" in request["url"] and request["url"].endswith("/graphql.json")
    assert request["headers"]["x-shopify-access-token"] == ADMIN_TOKEN
    assert "shopify-storefront-private-token" not in request["headers"] and "shopify-storefront-buyer-ip" not in request["headers"]
    assert request["variables"] == {"query": "name:1001"}
    assert EMAIL not in request["raw"] and "90000" not in request["raw"]  # the contact is never sent to the search
    assert ADMIN_TOKEN not in repr(adapter._admin) and isinstance(adapter._admin, ShopifyAdminClient)


@pytest.mark.parametrize("number", ["1001 OR name:*", "1001; drop", "name:1001 email:*", "", "   ", "#", "x" * 21, "10 01", "'1001'", "10*"])
def test_an_odd_order_number_never_reaches_shopify(number):
    fake = FakeAdmin()
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(fake))
    assert adapter.find_order(number, EMAIL) is None
    assert fake.requests == []


def test_a_near_match_from_the_search_is_never_accepted():
    # Shopify's search may return neighbours; only the exact number counts
    fake = FakeAdmin([order_node("10010"), order_node("21001"), order_node("1001-B")])
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(fake))
    assert adapter.find_order("1001", EMAIL) is None


def test_the_right_contact_in_any_form_finds_the_order_and_the_wrong_one_does_not():
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(FakeAdmin()))
    for contact in (EMAIL, EMAIL.upper(), PHONE, "9000000001", "+91-90000-00001"):
        assert adapter.find_order("1001", contact) is not None, contact
    for contact in ("other@example.test", "9000000002", "", "12345"):
        assert adapter.find_order("1001", contact) is None, contact
    assert adapter.find_order("1002", EMAIL) is None


def test_an_order_with_no_email_or_phone_on_file_can_never_be_claimed():
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(FakeAdmin([order_node(email=None, phone=None)])))
    assert adapter.find_order("1001", EMAIL) is None and adapter.find_order("1001", "9000000001") is None


def test_the_mapped_order_is_complete_and_carries_no_personal_details():
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(FakeAdmin()))
    order = adapter.find_order("1001", EMAIL)
    assert (order.number, order.fulfilment, order.payment, order.total_minor, order.total_display) == ("1001", "fulfilled", "paid", 359800, "₹3,598")
    assert order.lines[0].quantity == 2 and order.shipments[0].status == "in_transit"
    assert str(order.shipments[0].estimated_delivery) == "2026-11-28"
    text = order.model_dump_json()
    assert EMAIL not in text and "90000" not in text


def test_an_unshipped_cancelled_order_is_mapped_honestly():
    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(FakeAdmin([order_node(tracking=False, cancelled=True)])))
    order = adapter.find_order("1001", EMAIL)
    assert order.cancelled and order.fulfilment == "unfulfilled" and order.shipments == []


def test_a_hostile_tracking_link_is_dropped():
    node = order_node()
    node["fulfillments"][0]["trackingInfo"][0]["url"] = "javascript:alert(1)"
    assert orders.map_order(node, with_shipments=True).shipments[0].tracking_url is None


def test_a_store_that_is_down_is_an_error_not_a_no_match():
    class Down(FakeAdmin):
        def __call__(self, request):
            import httpx2

            return httpx2.Response(503)

    adapter = ShopifyOrdersAdapter(make_client(FakeShopify()), make_admin_client(Down()))
    with pytest.raises(StoreUnavailableError):
        adapter.find_order("1001", EMAIL)


# ---------------------------------------------------------------- the admin credential


@pytest.fixture
def cipher() -> TokenCipher:
    return TokenCipher(Fernet.generate_key().decode())


def connect(db, cipher, project):
    save_store_connection(db, cipher, project_id=project.id, platform="shopify", shop_domain=f"s{uuid.uuid4().hex[:8]}.myshopify.com",
                          token_kind="storefront_private", token="shpat_TEST_storefront_1234567890")


def test_the_admin_token_is_sealed_loaded_and_never_stored_plain(db, cipher):
    project = create_project(db, "Admin Token Shop")
    connect(db, cipher, project)
    assert not project_allows_order_lookup(db, project.id) and load_admin_credentials(db, cipher, project_id=project.id) is None
    save_admin_token(db, cipher, project_id=project.id, token=ADMIN_TOKEN)
    row = db.scalar(select(StoreConnection).where(StoreConnection.project_id == project.id))
    assert ADMIN_TOKEN not in row.admin_encrypted_token and row.admin_key_version == 1
    credentials = load_admin_credentials(db, cipher, project_id=project.id)
    assert credentials.token == ADMIN_TOKEN and credentials.token_kind == "admin_read_orders" and ADMIN_TOKEN not in repr(credentials)
    assert project_allows_order_lookup(db, project.id)
    assert remove_admin_token(db, project_id=project.id) and not project_allows_order_lookup(db, project.id)


def test_the_two_tokens_cannot_be_swapped(db, cipher):
    project = create_project(db, "Swap Shop")
    connect(db, cipher, project)
    save_admin_token(db, cipher, project_id=project.id, token=ADMIN_TOKEN)
    row = db.scalar(select(StoreConnection).where(StoreConnection.project_id == project.id))
    row.encrypted_token, row.admin_encrypted_token = row.admin_encrypted_token, row.encrypted_token
    db.flush()
    with pytest.raises(SecretsError):
        load_store_credentials(db, cipher, project_id=project.id)
    with pytest.raises(SecretsError):
        load_admin_credentials(db, cipher, project_id=project.id)


def test_another_project_cannot_see_or_use_the_admin_token(db, cipher):
    mine, other = create_project(db, "Mine"), create_project(db, "Other")
    connect(db, cipher, mine)
    save_admin_token(db, cipher, project_id=mine.id, token=ADMIN_TOKEN)
    assert load_admin_credentials(db, cipher, project_id=other.id) is None and not project_allows_order_lookup(db, other.id)


def test_a_token_needs_a_connection_first_and_a_disabled_connection_gives_no_orders(db, cipher):
    from app.stores.connections import StoreConnectionError, disable_store_connection

    project = create_project(db, "No Connection Shop")
    with pytest.raises(StoreConnectionError):
        save_admin_token(db, cipher, project_id=project.id, token=ADMIN_TOKEN)
    connect(db, cipher, project)
    save_admin_token(db, cipher, project_id=project.id, token=ADMIN_TOKEN)
    disable_store_connection(db, project_id=project.id)
    assert not project_allows_order_lookup(db, project.id) and load_admin_credentials(db, cipher, project_id=project.id) is None


def test_the_order_tool_is_offered_only_to_projects_that_hold_the_token():
    assert "lookup_order" in default_registry.names and not ORDER_TOOL_NAMES & ALL_TOOL_NAMES
    assert default_registry.definitions(ALL_TOOL_NAMES) and "lookup_order" not in {d["function"]["name"] for d in default_registry.definitions(ALL_TOOL_NAMES)}


# ---------------------------------------------------------------- the tool


def test_the_customer_gets_their_order_and_the_contact_is_not_in_the_answer(db):
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    execution = lookup(context)
    assert execution.result.ok
    text = json.dumps(execution.result.data, ensure_ascii=False)
    assert '"number": "1001"' in text and "EX123456789" in text and "₹3,598" in text
    assert EMAIL not in text and "90000" not in text
    assert "do not guess" in execution.result.data["note"].lower() or "no estimated" in execution.result.data["note"].lower() or execution.result.data["note"]


def test_unknown_order_and_wrong_contact_give_the_same_answer(db, limits):
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    unknown, wrong = lookup(context, "9999", EMAIL), lookup(context, "1001", "someone@else.test")
    assert not unknown.result.ok and not wrong.result.ok
    assert unknown.result.error == wrong.result.error and unknown.result.error.code == ErrorCode.NOT_FOUND


def test_what_is_stored_never_holds_the_contact(db):
    context, project, session = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    good = lookup(context)
    assert good.arguments == {"order_number": "1001", "contact": REDACTED}
    assert EMAIL not in json.dumps(good.arguments)
    # arguments that do not even parse are not kept raw either
    broken = execute_tool(default_registry, "lookup_order", '{"order_number": "1001", "contact": "' + EMAIL, context)
    assert broken.arguments == REDACTED and not broken.result.ok
    # invalid but parseable
    invalid = execute_tool(default_registry, "lookup_order", {"order_number": "1001", "contact": EMAIL, "project_id": str(uuid.uuid4())}, context)
    assert not invalid.result.ok and EMAIL not in json.dumps(invalid.arguments)
    rows = db.scalars(select(OrderLookupAttempt).where(OrderLookupAttempt.project_id == project.id)).all()
    assert len(rows) == 1 and rows[0].ok and rows[0].order_hash == order_hash(project.id, "1001")
    assert "1001" not in rows[0].order_hash and EMAIL not in json.dumps([r.order_hash for r in rows])


def test_the_hash_depends_on_the_project_and_ignores_formatting():
    a, b = uuid.uuid4(), uuid.uuid4()
    assert order_hash(a, "#1001 ") == order_hash(a, "1001") and order_hash(a, "1001") != order_hash(b, "1001")


def test_guessing_is_stopped_before_the_store_is_asked(db, limits):
    class Spy(MockFullAdapter):
        calls = 0

        def find_order(self, order_number, contact):
            type(self).calls += 1
            return super().find_order(order_number, contact)

    context, *_ = make_context(db, Spy(DEFAULT_CATALOGUE))
    for n in range(3):
        assert lookup(context, str(2000 + n)).result.error.code == ErrorCode.NOT_FOUND
    stopped = lookup(context, "1001", EMAIL)  # even the CORRECT details are refused once the budget is used up
    assert stopped.result.error.code == ErrorCode.RATE_LIMITED and stopped.result.error.message == TOO_MANY
    assert Spy.calls == 3


def test_cycling_through_many_orders_is_stopped_even_if_some_succeed(db, limits):
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    outcomes = [lookup(context, "1001", EMAIL).result.ok for _ in range(7)]
    assert outcomes == [True] * 6 + [False]  # six tries in the hour, then no more


def test_the_whole_project_is_limited_but_another_project_is_not(db, limits):
    adapter = MockFullAdapter(DEFAULT_CATALOGUE)
    first, project, _ = make_context(db, adapter)
    for n in range(3):
        lookup(first, str(3000 + n))
    second, _, _ = make_context(db, adapter, project=project, session=create_session(db, project.id, "https://order-shop.example.test")[0])
    for n in range(2):
        lookup(second, str(4000 + n))  # a different visitor of the same project: 5 failures in all now
    third, _, _ = make_context(db, adapter, project=project, session=create_session(db, project.id, "https://order-shop.example.test")[0])
    assert lookup(third, "1001", EMAIL).result.error.code == ErrorCode.RATE_LIMITED
    elsewhere, *_ = make_context(db, adapter)
    assert lookup(elsewhere, "1001", EMAIL).result.ok


def test_a_store_that_is_down_does_not_count_against_the_customer(db, limits):
    class Down(MockFullAdapter):
        def find_order(self, order_number, contact):
            raise StoreUnavailableError("down")

    context, project, _ = make_context(db, Down(DEFAULT_CATALOGUE))
    for _ in range(5):
        assert lookup(context).result.error.code == ErrorCode.UNAVAILABLE
    assert db.scalars(select(OrderLookupAttempt).where(OrderLookupAttempt.project_id == project.id)).all() == []


def test_zero_turns_the_limits_off(db, monkeypatch):
    for name in ("limit_order_failures_per_session_hour", "limit_order_attempts_per_session_hour", "limit_order_failures_per_project_hour"):
        monkeypatch.setattr(settings, name, 0)
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    assert all(lookup(context, str(5000 + n)).result.error.code == ErrorCode.NOT_FOUND for n in range(10))


def test_a_store_without_order_lookup_says_so_plainly(db):
    context, *_ = make_context(db, MockCommerceAdapter(DEFAULT_CATALOGUE))
    result = lookup(context).result
    assert result.error.code == ErrorCode.UNSUPPORTED and "does not support" in result.error.message


def test_without_a_visitor_session_nothing_is_looked_up(db):
    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    from dataclasses import replace

    result = lookup(replace(context, session_id=None)).result
    assert result.error.code == ErrorCode.NOT_FOUND


def test_a_tool_not_allowed_for_the_project_is_refused(db):
    from dataclasses import replace

    context, *_ = make_context(db, MockFullAdapter(DEFAULT_CATALOGUE))
    result = lookup(replace(context, allowed_tools=ALL_TOOL_NAMES)).result  # the project did not opt in
    assert result.error.code == ErrorCode.NOT_ALLOWED

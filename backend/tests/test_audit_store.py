"""Store, answer-check and confirmation fixes of the 2026-12-29 audit (D-101). No AI, store or network."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.actions import MESSAGES
from app.db import engine, get_db
from app.main import app
from app.routers import store as store_router
from app.agent.grounding import check_grounding
from app.agent.loop import CART_CHANGED_TEXT, run_agent
from app.ai.scripted import ScriptedAIService, call_tools
from app.ai.types import AIServiceError, ToolCallRequest
from app.commerce.bigcommerce.mapping import _fulfilment
from app.commerce.matching import options_match
from app.commerce.shopify.client import ShopifyStorefrontClient, shared_http_client
from app.commerce.shopify.mapping import search_words
from app.commerce.shopify.orders import map_order
from app.commerce.adapter import Capability, CartRefusedError, StoreUnavailableError
from app.commerce.models import CartChange, InventoryInfo, SearchResult
from app.commerce.shopify import carts
from app.commerce.shopify.adapter import ShopifyCommerceAdapter
from app.models import StoreConnection
from app.projects import create_project
from app.security.crypto import TokenCipher
from app.stores.connections import save_store_connection
from app.tools.commerce_tools import check_inventory, search_products
from app.tools.schemas import CheckInventoryArgs, SearchProductsArgs
from app.tools.context import ToolContext
from app.tools.executor import ToolExecution
from app.models import DEFAULT_PROJECT_ID
from app.tools.default_registry import default_registry
from app.tools.schemas import ToolResult
from test_actions import World, db, proposed, world  # noqa: F401 (pytest fixtures)


@pytest.mark.parametrize(
    "options, wanted, found",
    [
        ({"Size": "Small"}, {"size": "S"}, True),
        ({"Shoe Size": "9"}, {"size": "9"}, True),
        ({"Colour": "Red"}, {"color": "red"}, True),
        ({"Size": "Large"}, {"size": "S"}, False),
        ({"Ring Size": "9", "Band Size": "7"}, {"size": "9"}, False),  # which one is meant is not known
        ({"Color": "Red"}, {"size": "S"}, False),
    ],
)
def test_a_size_or_colour_is_found_however_the_store_writes_it(options, wanted, found):
    assert options_match(options, wanted) is found


def test_a_model_number_survives_a_price_filter():
    assert search_words("iphone 15 case under 30", drop_numbers=True, price_numbers={"30"}) == ["iphone", "15", "case"]
    assert search_words("case under 2,000", drop_numbers=True, price_numbers={"2000"}) == ["case"]


@pytest.mark.parametrize(
    "order, status_id, expected",
    [
        ({"items_shipped": 2, "items_total": 2}, 14, "fulfilled"),
        ({"items_shipped": 1, "items_total": 2}, 4, "partial"),
        ({"items_shipped": 0, "items_total": 2}, 14, "unfulfilled"),
    ],
)
def test_a_refunded_order_that_was_sent_is_not_reported_unshipped(order, status_id, expected):
    assert _fulfilment(order, status_id) == expected


def test_an_order_without_a_total_is_an_error_not_a_total_of_zero():
    with pytest.raises(StoreUnavailableError):
        map_order({"name": "#1001", "createdAt": "2026-01-01T00:00:00Z"}, with_shipments=False)


@pytest.mark.parametrize("body", [b'{"data":{"cart":null},"errors":[{"extensions":{"code":"THROTTLED"}}]}', b'{"data":{},"errors":[{}]}'])
def test_a_store_error_is_never_read_as_nothing_found(body, monkeypatch):
    client = ShopifyStorefrontClient.__new__(ShopifyStorefrontClient)
    client._domain, client._token, client._url, client._buyer_ip = "a.myshopify.com", "t", "https://a.myshopify.com", None
    monkeypatch.setattr(client, "_post", lambda payload, headers: (200, body, None))
    monkeypatch.setattr(ShopifyStorefrontClient, "_headers", lambda self: {}, raising=False)
    with pytest.raises(StoreUnavailableError):
        client.query("query { cart { id } }")


def test_a_cookie_from_one_store_is_never_kept():
    client = shared_http_client()
    import httpx2

    request = httpx2.Request("GET", "https://one.myshopify.com/api")
    response = httpx2.Response(200, headers={"set-cookie": "who=one; Path=/"}, request=request)
    client.cookies.extract_cookies(response)
    assert len(client.cookies.jar) == 0


@pytest.mark.parametrize(
    "answer",
    [
        "I've added it to your cart.",
        "Done \u2014 the board has been added to your cart.",
        "I\u2019ve submitted your return for order 1001.",
        "Your refund has been processed.",
    ],
)
def test_claiming_an_action_that_no_tool_did_is_refused(answer):
    assert [v.kind for v in check_grounding(answer, tool_results="", done=frozenset({"search_products"}))] == ["action"]


@pytest.mark.parametrize(
    "answer, done, earlier",
    [
        ("I've added it to your cart.", {"change_cart"}, []),
        ("Yes, I added it to your cart earlier.", set(), ["I've added it to your cart."]),
        ("I've sent your return question to the team.", {"request_human_help"}, []),
        ("Once your return has been processed, the money comes back in five days.", set(), []),
        ("I have not added anything to your cart yet.", set(), []),
        ("Press Confirm and the return request goes to the store team.", {"request_return"}, []),
    ],
)
def test_true_or_conditional_statements_are_left_alone(answer, done, earlier):
    assert check_grounding(answer, tool_results="", earlier_answers=earlier, done=frozenset(done)) == []


def test_a_currency_outside_the_common_four_is_still_checked():
    found = check_grounding("It costs CHF 999.", tool_results='{"price_display": "CHF 45"}')
    assert [v.kind for v in found] == ["price"]


# ---------------------------------------------------------------- return requests (real PostgreSQL, rolled back)


def test_a_failure_while_confirming_does_not_block_the_order_for_ever(world, monkeypatch):
    action_id = proposed(world)
    monkeypatch.setattr(world.adapter, "get_order", lambda number: (_ for _ in ()).throw(KeyError("createdAt")))
    outcome = world.confirm(action_id)
    assert outcome.status == "failed" and outcome.message == MESSAGES["failed"]
    monkeypatch.undo()
    assert world.row(action_id).status == "failed" and world.propose().ok


def test_a_request_left_executing_by_a_restart_stops_blocking_after_a_while(world, db):
    action_id = proposed(world)
    row = world.row(action_id)
    row.status, row.updated_at = "executing", datetime.now(timezone.utc)
    db.commit()
    assert not world.propose().ok
    world.row(action_id).updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db.commit()
    assert world.propose().ok


def test_two_chats_cannot_both_send_a_return_for_one_order(db):
    first = World(db)
    second = World(db, project=first.project)
    one, two = proposed(first), proposed(second)
    assert first.confirm(one).status == "executed"
    outcome = second.confirm(two)
    assert outcome.status == "refused" and "already been sent" in outcome.message
    assert second.row(two).status == "refused"


# ---------------------------------------------------------------- the AI fails after the store's cart changed


def test_a_cart_change_is_reported_even_if_the_ai_then_fails(monkeypatch):
    done = ToolExecution("change_cart", {}, ToolResult.success({"cart": None}), 1)
    monkeypatch.setattr("app.agent.loop.execute_tool", lambda registry, name, arguments, context: done)
    ai = ScriptedAIService([call_tools(ToolCallRequest("1", "change_cart", "{}")), AIServiceError("busy")])
    result = run_agent(ai, default_registry, ToolContext.for_project(DEFAULT_PROJECT_ID), [], "add it", system_prompt="s")
    assert result.text == CART_CHANGED_TEXT


def test_an_ai_failure_with_nothing_changed_still_fails_the_turn():
    ai = ScriptedAIService([AIServiceError("busy")])
    with pytest.raises(AIServiceError):
        run_agent(ai, default_registry, ToolContext.for_project(DEFAULT_PROJECT_ID), [], "hello", system_prompt="s")


# ---------------------------------------------------------------- what the assistant is told


class Stub:
    capabilities = frozenset(Capability)

    def __init__(self, **answers):
        for name, answer in answers.items():
            setattr(self, name, lambda *args, _answer=answer: _answer)


def test_a_variant_that_was_never_read_is_unknown_not_missing():
    info = InventoryInfo(product_id="1", product_title="Boot", in_stock=False, variants=[], available_options={}, variants_truncated=True)
    context = SimpleNamespace(commerce=lambda: Stub(check_inventory=info))
    data = check_inventory(CheckInventoryArgs(product_id="1", size="15"), context)
    assert "in_stock" not in data and "could NOT be checked" in data["note"]


def test_a_count_of_one_page_is_not_given_as_the_shops_total():
    result = SearchResult(products=[], total_matches=10, more_available=True)
    context = SimpleNamespace(commerce=lambda: Stub(search_products=result))
    assert "total_matches" not in search_products(SearchProductsArgs(query="shirt"), context)


def test_a_cart_change_refused_halfway_says_that_part_was_made(monkeypatch):
    line = SimpleNamespace(line_id="L1", variant_id="gid://shopify/ProductVariant/1", quantity=1)
    cart = SimpleNamespace(lines=[line])
    answers = iter([{"cartLinesRemove": {}}, {"cartLinesUpdate": {"userErrors": [{"message": "no"}]}}])
    adapter = ShopifyCommerceAdapter(SimpleNamespace(query=lambda *args, **kwargs: next(answers)))
    monkeypatch.setattr(adapter, "get_cart", lambda cart_id: cart)
    monkeypatch.setattr(adapter, "_check_resulting_cart", lambda current, changes: None)
    monkeypatch.setattr(carts, "map_cart", lambda node: cart)
    changes = [CartChange(op="remove", line_id="L1"), CartChange(op="set_quantity", line_id="L2", quantity=3)]
    with pytest.raises(CartRefusedError, match="Only part"):
        adapter.change_cart("c", changes)


def test_connecting_a_different_shop_drops_the_old_order_reading_token(db):
    project = create_project(db, f"Move {uuid.uuid4().hex[:6]}")
    cipher = TokenCipher(Fernet.generate_key().decode())
    first, second = f"a{uuid.uuid4().hex[:10]}.myshopify.com", f"b{uuid.uuid4().hex[:10]}.myshopify.com"
    keep = dict(project_id=project.id, platform="shopify", token_kind="storefront_private", token="token-value")
    save_store_connection(db, cipher, shop_domain=first, **keep)
    row = db.query(StoreConnection).filter_by(project_id=project.id).one()
    row.admin_encrypted_token, row.admin_key_version = "sealed-admin", 1
    db.commit()
    save_store_connection(db, cipher, shop_domain=first, **keep)  # the same shop: kept
    assert row.admin_encrypted_token == "sealed-admin"
    save_store_connection(db, cipher, shop_domain=second, **keep)
    db.commit()
    db.refresh(row)
    assert row.admin_encrypted_token is None and row.admin_key_version is None


@pytest.mark.parametrize("platform, address", [("shopify", "audit-token.myshopify.com"), ("bigcommerce", "abc123def4"), ("magento", "shop.example.com")])
@pytest.mark.parametrize("token", ["caf\u00e9-token-value-123456", "two words 123456789012345", "line\nbreak-123456789012345"])
def test_a_token_that_cannot_be_sent_is_refused_before_the_store_is_asked(platform, address, token, monkeypatch):
    monkeypatch.setattr(store_router, "get_token_cipher", lambda: TokenCipher(Fernet.generate_key().decode()))
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    app.dependency_overrides[get_db] = lambda: session
    try:
        web = TestClient(app, raise_server_exceptions=False)
        owner = {"X-Dev-User-Id": str(uuid.uuid4())}
        project = web.post("/api/projects", json={"name": f"Token {uuid.uuid4().hex[:8]}"}, headers=owner).json()
        answer = web.put(f"/api/projects/{project['id']}/store", json={"platform": platform, "shop_domain": address, "token": token}, headers=owner)
        assert answer.status_code == 422, answer.text
        assert token not in answer.text
    finally:
        app.dependency_overrides.clear()
        session.close()
        outer.rollback()
        connection.close()

"""The shopper's own Shopify cart (docs/BROWSER_CART_DESIGN.md): the snapshot, the queued operations, and the chat path."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import update

from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, call_tool, text
from app.browser_cart import BrowserCart, CartOp, numeric_variant_id
from app.db import get_db
from app.main import app
from app.models import DEFAULT_PROJECT_ID, ProjectSettings
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from tests.test_chat_tools import db  # noqa: F401  (the rolled-back session fixture)

LINE = {"key": "abc:123", "variant_id": "68540655862004", "product_title": "Ski Wax", "variant_title": "Sample", "quantity": 2, "unit_price_minor": 995}


def snapshot(*lines):
    return BrowserCart.model_validate({"currency": "INR", "lines": list(lines)})


def context(cart):
    return ToolContext(project_id=DEFAULT_PROJECT_ID, allowed_tools=frozenset(default_registry.names), browser_cart=cart)


def run(tool, arguments, ctx):
    return execute_tool(default_registry, tool, arguments, ctx)


# ---------------------------------------------------------------- the snapshot is strict

@pytest.mark.parametrize(
    "bad",
    [
        {"currency": "rupees", "lines": []},
        {"currency": "INR", "lines": [], "checkout_url": "https://evil.example"},
        {"currency": "INR", "lines": [{**LINE, "quantity": 0}]},
        {"currency": "INR", "lines": [{**LINE, "variant_id": "gid://x"}]},
        {"currency": "INR", "lines": [{**LINE, "extra": 1}]},
        {"currency": "INR", "lines": [LINE, LINE]},  # the same key twice
        {"currency": "INR", "lines": [{**LINE, "key": str(i)} for i in range(51)]},
        {"currency": "INR", "lines": [{**LINE, "product_title": "a\x00b"}]},
    ],
)
def test_a_bad_snapshot_is_refused(bad):
    with pytest.raises(ValidationError):
        BrowserCart.model_validate(bad)


@pytest.mark.parametrize(
    "given,expected",
    [("gid://shopify/ProductVariant/68540655829236", 68540655829236), ("123", 123), ("gid://shopify/Product/55", None), ("abc", None), ("", None)],
)
def test_variant_ids_become_numbers_or_nothing(given, expected):
    assert numeric_variant_id(given) == expected


# ---------------------------------------------------------------- get_cart

def test_get_cart_reads_the_snapshot():
    done = run("get_cart", {}, context(snapshot(LINE)))
    cart = done.result.data["cart"]
    assert cart["total_quantity"] == 2 and cart["subtotal"] == "₹19.90"
    assert cart["lines"][0] == {"line": 1, "product": "Ski Wax", "variant": "Sample", "quantity": 2, "unit_price": "₹9.95"}
    assert "key" not in json.dumps(cart) and "abc:123" not in json.dumps(cart)  # line keys never reach the AI
    assert "Do not write any link" in done.result.data["note"]


def test_an_empty_browser_cart_says_so():
    assert run("get_cart", {}, context(snapshot())).result.data["cart"] is None


# ---------------------------------------------------------------- change_cart queues operations

def test_add_queues_an_operation_with_a_numeric_variant_and_calls_no_store():
    ctx = context(snapshot())
    done = run("change_cart", {"changes": [{"op": "add", "variant_id": "gid://shopify/ProductVariant/68540655829236", "quantity": 3}]}, ctx)
    assert done.result.ok
    assert ctx.cart_ops == [CartOp(op="add", variant_id=68540655829236, quantity=3)]
    assert "right now" in done.result.data["note"] and "do not write any link" in done.result.data["note"]


def test_set_quantity_and_remove_use_the_line_key_from_the_snapshot():
    ctx = context(snapshot(LINE))
    run("change_cart", {"changes": [{"op": "set_quantity", "line": 1, "quantity": 5}, {"op": "remove", "line": 1}]}, ctx)
    assert ctx.cart_ops == [CartOp(op="change", key="abc:123", quantity=5), CartOp(op="change", key="abc:123", quantity=0)]


def test_a_missing_line_or_a_made_up_variant_queues_nothing():
    ctx = context(snapshot(LINE))
    gone = run("change_cart", {"changes": [{"op": "remove", "line": 4}]}, ctx)
    made_up = run("change_cart", {"changes": [{"op": "add", "variant_id": "shoes", "quantity": 1}]}, ctx)
    mixed = run("change_cart", {"changes": [{"op": "add", "variant_id": "7", "quantity": 1}, {"op": "remove", "line": 9}]}, ctx)
    assert not gone.result.ok and not made_up.result.ok and not mixed.result.ok
    assert ctx.cart_ops == []  # even the valid first change of a refused request is not queued


def test_too_many_operations_in_one_reply_are_refused():
    ctx = context(snapshot())
    change = {"op": "add", "variant_id": "7", "quantity": 1}
    for _ in range(2):
        assert run("change_cart", {"changes": [change] * 5}, ctx).result.ok
    assert not run("change_cart", {"changes": [change]}, ctx).result.ok
    assert len(ctx.cart_ops) == 10


# ---------------------------------------------------------------- the chat path

@pytest.fixture
def shopper(db, monkeypatch):  # noqa: F811
    db.execute(update(ProjectSettings).where(ProjectSettings.project_id == DEFAULT_PROJECT_ID).values(enable_cart_tools=True))
    monkeypatch.setattr("app.routers.chat.project_store_has_carts", lambda project_id: True)
    monkeypatch.setattr("app.routers.chat.project_store_is_shopify", lambda project_id: True)

    def send(steps, body):
        ai = ScriptedAIService(steps)
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_ai_service] = lambda: ai
        try:
            return TestClient(app).post("/api/chat", json=body)
        finally:
            app.dependency_overrides.clear()

    return send


def test_the_chat_returns_the_operations_for_the_widget(shopper):
    steps = [call_tool("change_cart", json.dumps({"changes": [{"op": "add", "variant_id": "gid://shopify/ProductVariant/9", "quantity": 1}]})), text("Adding it now.")]
    response = shopper(steps, {"message": "add it", "browser_cart": {"currency": "INR", "lines": []}})
    assert response.status_code == 200, response.text
    assert response.json()["cart_ops"] == [{"op": "add", "variant_id": 9, "key": None, "quantity": 1}]


def test_without_a_snapshot_there_are_no_operations(shopper):
    response = shopper([text("Hello.")], {"message": "hi"})
    assert response.json()["cart_ops"] == []


def test_a_non_shopify_store_ignores_the_snapshot(shopper, monkeypatch):
    monkeypatch.setattr("app.routers.chat.project_store_is_shopify", lambda project_id: False)
    steps = [call_tool("get_cart", "{}"), text("Your cart is empty.")]
    response = shopper(steps, {"message": "what is in my cart", "browser_cart": {"currency": "INR", "lines": [LINE]}})
    assert response.status_code == 200 and response.json()["cart_ops"] == []


def test_a_snapshot_with_extra_fields_is_a_422(shopper):
    response = shopper([text("x")], {"message": "hi", "browser_cart": {"currency": "INR", "lines": [], "checkout_url": "https://evil.example"}})
    assert response.status_code == 422

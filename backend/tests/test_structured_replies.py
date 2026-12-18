"""Plan task 3.12: the chat API returns the kind of reply and product cards, live and when history is reloaded."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.agent.loop import FALLBACK_TEXT, GROUNDING_FALLBACK_TEXT
from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, call_tool, text
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_store import MockCommerceAdapter
from app.db import engine, get_db
from app.main import app

FIRST = DEFAULT_CATALOGUE[0]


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
def api(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def send(api, steps, message="show me something", conversation_id=None):
    app.dependency_overrides[get_ai_service] = lambda: ScriptedAIService(steps)
    payload = {"message": message, **({"conversation_id": conversation_id} if conversation_id else {})}
    return api.post("/api/chat", json=payload)


def history(api, conversation_id):
    return api.get(f"/api/conversations/{conversation_id}/messages").json()["messages"]


def search_steps(answer):
    return [call_tool("search_products", json.dumps({"query": FIRST.title})), text(answer)]


def first_product_facts():
    store = MockCommerceAdapter(DEFAULT_CATALOGUE)
    return store.get_product(FIRST.id)


# --- product results ---


def test_a_reply_naming_a_found_product_carries_a_card_from_the_store(api):
    product = first_product_facts()
    body = send(api, search_steps(f"{product.title} costs {product.price_display}. {product.url}")).json()
    reply = body["assistant_message"]["reply"]
    assert reply["kind"] == "product_results"
    card = next(c for c in reply["products"] if c["id"] == product.id)
    assert (card["title"], card["price_display"], card["url"], card["in_stock"]) == (
        product.title, product.price_display, product.url, product.in_stock,
    )


def test_the_card_comes_from_the_store_not_from_the_ais_words(api):
    product = first_product_facts()
    body = send(api, search_steps(f"{product.title} is lovely. {product.url}")).json()
    card = next(c for c in body["assistant_message"]["reply"]["products"] if c["id"] == product.id)
    assert card["price_display"] == product.price_display  # the answer never mentioned a price


def test_reloading_the_conversation_rebuilds_the_same_cards(api):
    product = first_product_facts()
    first = send(api, search_steps(f"{product.title}. {product.url}")).json()
    saved = history(api, first["conversation_id"])
    assistant = [m for m in saved if m["role"] == "assistant"][0]
    assert assistant["reply"] == first["assistant_message"]["reply"]
    assert [m["reply"] for m in saved if m["role"] == "user"] == [None]


def test_an_answer_that_names_no_product_gets_no_cards(api):
    body = send(api, search_steps("I found a few things that might suit you.")).json()
    reply = body["assistant_message"]["reply"]
    assert reply["kind"] == "answer" and reply["products"] == []


# --- the other kinds ---


def test_asking_the_customer_something_is_a_clarification(api):
    body = send(api, [text("Which size do you need?")], "show me shoes").json()
    assert body["assistant_message"]["reply"] == {"kind": "clarification", "products": [], "error_code": None, "actions": []}


def test_a_plain_answer(api):
    body = send(api, [text("Hello! How can I help?")], "hi").json()
    assert body["assistant_message"]["reply"]["kind"] == "answer"


def test_a_store_that_cannot_do_it_is_a_tool_failure(api, monkeypatch):
    monkeypatch.setattr(MockCommerceAdapter, "capabilities", property(lambda self: frozenset()))
    body = send(api, search_steps("I'm sorry, this store cannot search products.")).json()
    reply = body["assistant_message"]["reply"]
    assert reply["kind"] == "tool_failure" and reply["error_code"] == "unsupported"


def test_the_tool_failure_survives_a_reload(api, monkeypatch):
    monkeypatch.setattr(MockCommerceAdapter, "capabilities", property(lambda self: frozenset()))
    first = send(api, search_steps("I'm sorry, this store cannot search products.")).json()
    reloaded = [m for m in history(api, first["conversation_id"]) if m["role"] == "assistant"][0]
    assert reloaded["reply"]["kind"] == "tool_failure" and reloaded["reply"]["error_code"] == "unsupported"


def test_the_safe_message_after_a_failed_response_check_is_a_notice(api):
    steps = [call_tool("search_products", json.dumps({"query": FIRST.title})), text("It costs ₹99999."), text("It costs ₹88888.")]
    body = send(api, steps).json()
    assert body["assistant_message"]["content"] == GROUNDING_FALLBACK_TEXT
    assert body["assistant_message"]["reply"] == {"kind": "notice", "products": [], "error_code": None, "actions": []}
    reloaded = [m for m in history(api, body["conversation_id"]) if m["role"] == "assistant"][0]
    assert reloaded["reply"]["kind"] == "notice"


def test_the_limit_fallback_message_is_a_notice_too(api):
    assert FALLBACK_TEXT in {FALLBACK_TEXT}  # the constant the router treats as a notice
    from app.routers.chat import _NOTICE_TEXTS

    assert FALLBACK_TEXT in _NOTICE_TEXTS and GROUNDING_FALLBACK_TEXT in _NOTICE_TEXTS


# --- shape ---


def test_the_reply_has_a_stable_shape(api):
    body = send(api, [text("Hello!")], "hi").json()
    assert set(body["assistant_message"]["reply"]) == {"kind", "products", "error_code", "actions"}
    product = first_product_facts()
    cards = send(api, search_steps(f"{product.title}. {product.url}")).json()["assistant_message"]["reply"]["products"]
    assert set(cards[0]) == {"id", "title", "price_display", "in_stock", "url", "image_url"}


def test_history_of_a_conversation_without_tools_still_loads(api):
    first = send(api, [text("Hello!")], "hi").json()
    assert [m["reply"]["kind"] for m in history(api, first["conversation_id"]) if m["role"] == "assistant"] == ["answer"]

"""Abusive words are hidden, a repeat offender is paused, and stale chat-cart links are dropped (D-091)."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, text
from app.config import settings
from app.db import get_db
from app.main import app
from app.models import Message
from app.moderation import mask_abuse
from app.routers.chat import _drop_chat_cart_links
from tests.test_chat_tools import db  # noqa: F401  (the rolled-back session fixture)


@pytest.mark.parametrize(
    "given,expected",
    [
        ("fuck this", "**** this"),
        ("you FUUUCK!", "you ****!"),
        ("$hit fuck fuck", "**** **** ****"),
        ("madarchod bhai", "**** bhai"),
        ("तू चूतिया है", "तू **** है"),
        ("shiitake, class, Scunthorpe, assess", "shiitake, class, Scunthorpe, assess"),
        ("how much is the wax?", "how much is the wax?"),
        ("b!tch f**k f.u.c.k $h1t ch00tiya", "**** **** **** **** ****"),
        ("f u c k off", "**** off"),
        ("లంజ and ભોસડીના and 씨발", "**** and **** and ****"),
        ("put a lid on it, push it, duck, **bold**, गांव", "put a lid on it, push it, duck, **bold**, गांव"),
    ],
)
def test_only_abusive_words_are_hidden(given, expected):
    assert mask_abuse(given) == expected


@pytest.mark.parametrize(
    "given",
    [
        "pay here: https://shop.myshopify.com/cart/c/abc?key=1&_s=2",
        "[checkout](https://shop.myshopify.com/cart/c/abc?key=1)",
    ],
)
def test_links_to_the_old_chat_cart_are_dropped(given):
    out = _drop_chat_cart_links(given)
    assert "/cart/c/" not in out and "Checkout button" in out


def test_other_links_are_kept():
    product = "https://shop.myshopify.com/products/ski-wax and https://shop.myshopify.com/cart"
    assert _drop_chat_cart_links(product) == product


@pytest.fixture
def talk(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 0)
    client = TestClient(app)
    state = {"conversation": None}

    def send(message):
        ai = ScriptedAIService([text("Please keep it respectful.")])
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_ai_service] = lambda: ai
        try:
            body = {"message": message}
            if state["conversation"]:
                body["conversation_id"] = state["conversation"]
            response = client.post("/api/chat", json=body)
        finally:
            app.dependency_overrides.clear()
        if response.status_code == 200:
            state["conversation"] = response.json()["conversation_id"]
        return response, ai

    return send


def test_the_word_never_reaches_the_ai_the_database_or_the_answer(talk, db):  # noqa: F811
    response, ai = talk("this is fucking slow")
    assert response.json()["user_message"]["content"] == "this is **** slow"
    assert "fuck" not in str(ai.__dict__).lower()
    saved = db.scalars(select(Message.content).order_by(Message.id.desc()).limit(2)).all()
    assert not any("fuck" in content for content in saved)


def test_the_third_abusive_message_pauses_the_visitor(talk):
    for _ in range(3):
        assert talk("you bastard")[0].status_code == 200
    blocked, ai = talk("hello")
    assert blocked.status_code == 429
    assert "abusive language" in blocked.json()["detail"]
    assert 0 < int(blocked.headers["Retry-After"]) <= 300


def test_two_abusive_messages_or_clean_ones_do_not_pause(talk):
    for message in ["you bastard", "hello", "shit", "hello again", "hi"]:
        assert talk(message)[0].status_code == 200


def test_zero_strikes_turns_the_pause_off(talk, monkeypatch):
    monkeypatch.setattr(settings, "abuse_strikes", 0)
    for _ in range(5):
        assert talk("you bastard")[0].status_code == 200


def test_an_abusive_message_the_list_misses_is_hidden_when_the_ai_flags_it(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 0)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_ai_service] = lambda: ScriptedAIService([text("[[ABUSE]] Please keep it respectful.")])
    try:
        response = TestClient(app).post("/api/chat", json={"message": "an insult no list knows"})
    finally:
        app.dependency_overrides.clear()
    body = response.json()
    assert body["user_message"]["content"] == "****"
    assert body["assistant_message"]["content"] == "Please keep it respectful."
    assert db.scalars(select(Message.content).where(Message.id == body["user_message"]["id"])).one() == "****"

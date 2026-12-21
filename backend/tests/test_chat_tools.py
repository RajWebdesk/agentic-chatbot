"""Phase 3, Step E: the chat endpoint with the agent loop and recorded tool calls."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, call_tool, call_tools, text
from app.ai.types import AITimeoutError, AIUnavailableError, ToolCallRequest
from app.agent.loop import FALLBACK_TEXT
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import DEFAULT_PROJECT_ID, Conversation, Message, ToolCall


@pytest.fixture
def db() -> Iterator[Session]:
    """A session inside an outer transaction that is rolled back after each test."""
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
def chat(db: Session):
    """Returns a function: chat(script_steps, message, conversation_id=None) -> response."""

    def send(steps, message="hello", conversation_id=None):
        ai = ScriptedAIService(steps)
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_ai_service] = lambda: ai
        try:
            payload = {"message": message}
            if conversation_id:
                payload["conversation_id"] = conversation_id
            return TestClient(app).post("/api/chat", json=payload), ai
        finally:
            app.dependency_overrides.clear()

    return send


def row_counts(db: Session) -> tuple[int, int, int]:
    """(conversations, messages, tool calls) already in the database. Tests compare before
    and after, so they stay correct even if your development database holds real test chats."""
    return tuple(
        db.scalar(select(func.count()).select_from(table)) for table in (Conversation, Message, ToolCall)
    )


def tool_rows(db: Session, conversation_id=None) -> list[ToolCall]:
    query = select(ToolCall).order_by(ToolCall.id)
    if conversation_id:
        query = query.where(ToolCall.conversation_id == conversation_id)
    return list(db.scalars(query))


# --- a chat that uses tools ---


def test_the_reply_comes_from_the_ai_after_it_used_a_tool(chat, db):
    response, ai = chat(
        [call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'), text("I found two pairs.")],
        "black shoes under 2000?",
    )
    body = response.json()
    assert response.status_code == 200
    assert body["assistant_message"]["content"] == "I found two pairs."
    assert body["user_message"]["content"] == "black shoes under 2000?"
    assert ai.steps_used == 2
    assert ai.messages_seen[0][0].role == "system"  # the agent's instructions went first


def test_each_tool_call_is_recorded_with_what_happened(chat, db):
    response, _ = chat(
        [call_tool("search_products", '{"query": "black shoes", "max_price": 2000}'), text("Two pairs.")]
    )
    body = response.json()
    rows = tool_rows(db, body["conversation_id"])

    assert len(rows) == 1
    row = rows[0]
    assert row.tool_name == "search_products"
    assert row.arguments == {"query": "black shoes", "max_price": 2000}
    assert row.ok is True and row.error_code is None
    assert [p["title"] for p in row.result["data"]["products"]] == [
        "FlexiSlip Slip-on Shoes",
        "UrbanStride Canvas Sneakers",
    ]
    assert row.sequence == 0 and row.duration_ms >= 0
    assert row.message_id == body["assistant_message"]["id"]  # linked to the reply it helped make
    assert str(row.project_id) == str(DEFAULT_PROJECT_ID)


def test_several_calls_keep_their_order(chat, db):
    response, _ = chat(
        [
            call_tool("search_products", '{"query": "oxford shirt"}', call_id="a"),
            call_tools(
                ToolCallRequest("b", "get_product_details", '{"product_id": "P1006"}'),
                ToolCallRequest("c", "search_knowledge", '{"question": "return policy"}'),
            ),
            text("Done."),
        ]
    )
    rows = tool_rows(db, response.json()["conversation_id"])
    assert [(r.sequence, r.tool_name) for r in rows] == [
        (0, "search_products"),
        (1, "get_product_details"),
        (2, "search_knowledge"),
    ]


def test_a_failed_tool_call_is_recorded_too(chat, db):
    response, _ = chat([call_tool("search_products", '{"max_price": "cheap"}'), text("Sorry, let me rephrase.")])
    row = tool_rows(db, response.json()["conversation_id"])[0]
    assert row.ok is False and row.error_code == "invalid_arguments"
    assert row.result["error"]["code"] == "invalid_arguments"


def test_an_invented_tool_is_recorded_as_refused(chat, db):
    response, _ = chat([call_tool("delete_all_orders", "{}"), text("I cannot do that.")])
    row = tool_rows(db, response.json()["conversation_id"])[0]
    assert (row.tool_name, row.ok, row.error_code) == ("delete_all_orders", False, "not_allowed")


def test_nul_characters_from_the_ai_never_reach_the_database(chat, db):
    """PostgreSQL JSON cannot store them: the AI's tool name, arguments and reply are cleaned."""
    response, _ = chat(
        [
            call_tool("bad" + chr(0) + "name", '{"query": "a\\u0000b"}'),
            call_tool("search_products", '{"query": "a\\u0000b"}'),
            text("All" + chr(0) + "done"),
        ]
    )
    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == "Alldone"
    rows = tool_rows(db, response.json()["conversation_id"])
    assert rows[0].tool_name == "badname"
    assert "\x00" not in json.dumps(rows[1].arguments) and rows[1].ok is False


def test_hitting_the_round_limit_still_saves_a_reply_and_the_records(chat, db, monkeypatch):
    monkeypatch.setattr(settings, "agent_max_tool_rounds", 1)
    response, _ = chat([call_tool("search_products", "{}"), call_tool("search_products", "{}"), call_tool("search_products", "{}")])
    assert response.status_code == 200
    assert response.json()["assistant_message"]["content"] == FALLBACK_TEXT
    rows = tool_rows(db, response.json()["conversation_id"])
    assert [r.ok for r in rows] == [True, False]  # one real run, one refused


def test_a_chat_without_tools_records_none(chat, db):
    response, _ = chat([text("Hello! How can I help?")], "hi")
    assert tool_rows(db, response.json()["conversation_id"]) == []


# --- failures save nothing ---


@pytest.mark.parametrize(
    ("error", "status"), [(AITimeoutError("slow"), 504), (AIUnavailableError("down"), 503)]
)
def test_an_ai_failure_after_a_tool_ran_saves_nothing(chat, db, error, status):
    before = row_counts(db)
    response, _ = chat([call_tool("search_products", "{}"), error])
    assert response.status_code == status
    assert row_counts(db) == before


def test_retry_after_a_failure_leaves_one_clean_set_of_records(chat, db):
    before = row_counts(db)
    failed, _ = chat([call_tool("search_products", "{}"), AITimeoutError("slow")], "shoes?")
    assert failed.status_code == 504
    assert row_counts(db) == before  # the failed attempt left nothing behind
    worked, _ = chat([call_tool("search_products", "{}"), text("Here you go.")], "shoes?")
    assert worked.status_code == 200
    # exactly one conversation, two messages and one tool record were added
    assert tuple(a - b for a, b in zip(row_counts(db), before)) == (1, 2, 1)


# --- what customers can see ---


def test_history_never_exposes_tool_details(chat, db):
    response, _ = chat([call_tool("get_product_details", '{"product_id": "P1013"}'), text("A black cap.")])
    conversation_id = response.json()["conversation_id"]

    app.dependency_overrides[get_db] = lambda: db
    try:
        history = TestClient(app).get(f"/api/conversations/{conversation_id}/messages")
    finally:
        app.dependency_overrides.clear()

    assert history.status_code == 200
    raw = history.text
    assert "get_product_details" not in raw and "variants" not in raw and "tool" not in raw.lower()
    assert [m["role"] for m in history.json()["messages"]] == ["user", "assistant"]


def test_the_chat_response_keeps_its_shape(chat):
    response, _ = chat([call_tool("search_products", "{}"), text("ok")])
    # `cart_ops` carries the shopper's-own-cart operations for the widget (docs/BROWSER_CART_DESIGN.md); empty here.
    assert set(response.json()) == {"conversation_id", "user_message", "assistant_message", "cart_ops"}
    assert response.json()["cart_ops"] == []
    # `reply` was added by plan task 3.12 (what kind of reply it is, and any product cards).
    assert set(response.json()["assistant_message"]) == {"id", "role", "content", "created_at", "reply"}
    assert response.json()["user_message"]["reply"] is None


def test_stored_history_replays_only_user_and_assistant_text_to_the_ai(chat, db):
    first, _ = chat([call_tool("search_products", '{"query": "shoes"}'), text("Two pairs.")], "shoes?")
    conversation_id = first.json()["conversation_id"]
    _, ai = chat([text("Sure.")], "and in blue?", conversation_id)

    roles = [m.role for m in ai.messages_seen[0]]
    assert roles == ["system", "user", "assistant", "user"]  # no tool messages from the earlier turn

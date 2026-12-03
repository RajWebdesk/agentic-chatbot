"""Plan task 3.15 (Scope V2 section 11): what each reply used is recorded, per project, in the same transaction."""

import json
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.scripted import ScriptedAIService, call_tool, text
from app.ai.types import AIUnavailableError, ModelResponse, TokenUsage
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.config import Settings, settings
from app.db import engine, get_db
from app.main import app
from app.models import DEFAULT_PROJECT_ID, Conversation, Message, Project, UsageRecord
from app.usage import build_usage_record, estimate_cost_micros, usage_summary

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


def send(api, steps, message="hello", conversation_id=None):
    app.dependency_overrides[get_ai_service] = lambda: ScriptedAIService(steps)
    payload = {"message": message, **({"conversation_id": conversation_id} if conversation_id else {})}
    return api.post("/api/chat", json=payload)


def records_for(db, conversation_id) -> list[UsageRecord]:
    return list(db.scalars(select(UsageRecord).where(UsageRecord.conversation_id == uuid.UUID(conversation_id)).order_by(UsageRecord.id)))


def new_project(db, name="Another business") -> uuid.UUID:
    project = Project(name=name)
    db.add(project)
    db.flush()
    return project.id


def reply_in(db, project_id, **overrides) -> UsageRecord:
    """A conversation, an assistant message and a usage record for it, created directly in `project_id`."""
    conversation = Conversation(project_id=project_id)
    db.add(conversation)
    db.flush()
    message = Message(conversation_id=conversation.id, project_id=project_id, role="assistant", content="ok")
    db.add(message)
    db.flush()
    values = dict(model_calls=1, input_tokens=100, output_tokens=20, tool_calls=0, latency_ms=500, guard="ok")
    values.update(overrides)
    record = build_usage_record(project_id=project_id, conversation_id=conversation.id, message_id=message.id, **values)
    db.add(record)
    db.flush()
    return record


# --- recorded with each reply ---


def test_every_reply_saves_exactly_one_usage_record(api, db):
    first = send(api, [text("Hello!")]).json()
    records = records_for(db, first["conversation_id"])
    assert len(records) == 1
    assert records[0].message_id == first["assistant_message"]["id"]
    second = send(api, [text("Again!")], "more", first["conversation_id"]).json()
    assert [r.message_id for r in records_for(db, first["conversation_id"])] == [first["assistant_message"]["id"], second["assistant_message"]["id"]]


def test_the_record_holds_calls_tokens_tools_and_time(api, db):
    steps = [
        ModelResponse(tool_calls=call_tool("search_products", json.dumps({"query": FIRST.title})).tool_calls, usage=TokenUsage(100, 10)),
        ModelResponse(text=f"{FIRST.title} is nice.", usage=TokenUsage(250, 40)),
    ]
    body = send(api, steps).json()
    record = records_for(db, body["conversation_id"])[0]
    assert (record.model_calls, record.input_tokens, record.output_tokens, record.tool_calls) == (2, 350, 50, 1)
    assert record.guard == "ok" and isinstance(record.latency_ms, int) and record.latency_ms >= 0
    assert record.project_id == DEFAULT_PROJECT_ID and record.created_at is not None


def test_a_provider_that_reports_no_usage_records_zero_tokens(api, db):
    record = records_for(db, send(api, [text("Hello!")]).json()["conversation_id"])[0]
    assert (record.input_tokens, record.output_tokens) == (0, 0)


def test_the_provider_and_model_in_use_are_recorded(api, db, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_model", "gemini-test-model")
    assert (lambda r: (r.provider, r.model))(records_for(db, send(api, [text("Hi")]).json()["conversation_id"])[0]) == ("gemini", "gemini-test-model")


def test_the_fake_ai_is_recorded_as_such(api, db):
    record = records_for(db, send(api, [text("Hi")]).json()["conversation_id"])[0]
    assert (record.provider, record.model) == ("fake", "fake")


def test_a_corrected_and_a_replaced_answer_are_recorded_as_such(api, db):
    search = ModelResponse(tool_calls=call_tool("search_products", json.dumps({"query": FIRST.title})).tool_calls)
    corrected = send(api, [search, text("It costs ₹99999."), text(f"{FIRST.title} is nice.")]).json()
    replaced = send(api, [search, text("It costs ₹99999."), text("It costs ₹88888.")]).json()
    assert records_for(db, corrected["conversation_id"])[0].guard == "corrected"
    assert records_for(db, corrected["conversation_id"])[0].model_calls == 3
    assert records_for(db, replaced["conversation_id"])[0].guard == "replaced"


def test_a_failed_turn_saves_no_usage(api, db):
    before = db.scalar(select(func.count()).select_from(UsageRecord))
    app.dependency_overrides[get_ai_service] = lambda: ScriptedAIService([AIUnavailableError("busy")])
    assert api.post("/api/chat", json={"message": "hello"}).status_code == 503
    assert db.scalar(select(func.count()).select_from(UsageRecord)) == before


def test_usage_never_appears_in_the_messages_the_customer_sees(api):
    body = send(api, [text("Hello!")]).json()
    assert "usage" not in json.dumps(body).lower() and "tokens" not in json.dumps(body).lower()


# --- the cost estimate ---


@pytest.mark.parametrize(
    "tokens_in, tokens_out, price_in, price_out, expected",
    [
        (1_000_000, 0, 0.10, 0.40, 100_000),  # one million input tokens at $0.10 = 10 cents = 100,000 micro-dollars
        (0, 1_000_000, 0.10, 0.40, 400_000),
        (1000, 500, 0.10, 0.40, 300),  # 1000 x 0.10 + 500 x 0.40
        (0, 0, 0.10, 0.40, 0),
        (123, 456, 0.0, 0.0, 0),
    ],
)
def test_the_cost_estimate_is_tokens_times_price(tokens_in, tokens_out, price_in, price_out, expected):
    assert estimate_cost_micros(tokens_in, tokens_out, price_in, price_out) == expected


@pytest.mark.parametrize("price_in, price_out", [(None, None), (0.1, None), (None, 0.4)])
def test_without_both_prices_there_is_no_estimate(price_in, price_out):
    assert estimate_cost_micros(1000, 1000, price_in, price_out) is None


def test_a_reply_gets_an_estimate_only_when_prices_are_configured(api, db, monkeypatch):
    steps = lambda: [ModelResponse(text="Hi", usage=TokenUsage(2000, 1000))]  # noqa: E731
    without = records_for(db, send(api, steps()).json()["conversation_id"])[0]
    assert without.estimated_cost_micros is None
    monkeypatch.setattr(settings, "ai_input_price_per_million_tokens", 0.10)
    monkeypatch.setattr(settings, "ai_output_price_per_million_tokens", 0.40)
    with_prices = records_for(db, send(api, steps()).json()["conversation_id"])[0]
    assert with_prices.estimated_cost_micros == 600  # 2000 x 0.10 + 1000 x 0.40


@pytest.mark.parametrize("name", ["ai_input_price_per_million_tokens", "ai_output_price_per_million_tokens"])
def test_prices_must_not_be_negative_and_blank_means_unset(name):
    with pytest.raises(Exception):
        Settings(postgres_password="x", **{name: -1})
    assert getattr(Settings(postgres_password="x", **{name: ""}), name) is None
    assert getattr(Settings(postgres_password="x", **{name: "0.25"}), name) == 0.25


# --- what the database refuses ---


def test_a_usage_record_cannot_be_filed_under_another_project(db):
    mine = reply_in(db, DEFAULT_PROJECT_ID)
    other = new_project(db)
    stolen = build_usage_record(
        project_id=other, conversation_id=mine.conversation_id, message_id=mine.message_id,
        model_calls=1, input_tokens=1, output_tokens=1, tool_calls=0, latency_ms=1, guard="ok",
    )
    db.add(stolen)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_a_reply_has_at_most_one_usage_record(db):
    first = reply_in(db, DEFAULT_PROJECT_ID)
    twin = build_usage_record(
        project_id=DEFAULT_PROJECT_ID, conversation_id=first.conversation_id, message_id=first.message_id,
        model_calls=1, input_tokens=1, output_tokens=1, tool_calls=0, latency_ms=1, guard="ok",
    )
    db.add(twin)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


@pytest.mark.parametrize("column, value", [("input_tokens", -1), ("latency_ms", -5), ("estimated_cost_micros", -1)])
def test_negative_numbers_are_refused_by_the_database(db, column, value):
    record = reply_in(db, DEFAULT_PROJECT_ID)
    setattr(record, column, value)
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_an_unknown_guard_state_is_refused_by_the_database(db):
    record = reply_in(db, DEFAULT_PROJECT_ID)
    record.guard = "maybe"
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_the_builder_keeps_values_inside_what_the_database_accepts(db):
    record = reply_in(db, DEFAULT_PROJECT_ID, model_calls=-3, input_tokens=-1, latency_ms=-9, guard="nonsense")
    assert (record.model_calls, record.input_tokens, record.latency_ms, record.guard) == (0, 0, 0, "off")


def test_deleting_a_message_deletes_its_usage_record(db):
    record = reply_in(db, DEFAULT_PROJECT_ID)
    message = db.get(Message, record.message_id)
    db.delete(message)
    db.flush()
    assert db.scalar(select(func.count()).select_from(UsageRecord).where(UsageRecord.id == record.id)) == 0


# --- totals for one project ---


def test_totals_add_up_the_records_of_one_project(db):
    project = new_project(db)
    reply_in(db, project, model_calls=2, input_tokens=100, output_tokens=10, tool_calls=1, latency_ms=1000, guard="ok")
    reply_in(db, project, model_calls=3, input_tokens=300, output_tokens=30, tool_calls=2, latency_ms=3000, guard="corrected")
    summary = usage_summary(db, project_id=project)
    assert (summary.replies, summary.model_calls, summary.input_tokens, summary.output_tokens, summary.tool_calls) == (2, 5, 400, 40, 3)
    assert summary.average_latency_ms == 2000
    assert summary.guard_counts == {"ok": 1, "corrected": 1}
    assert summary.estimated_cost_micros is None


def test_the_totals_of_one_project_never_include_another(db):
    mine, theirs = new_project(db, "mine"), new_project(db, "theirs")
    reply_in(db, mine, input_tokens=100)
    reply_in(db, theirs, input_tokens=9999)
    assert usage_summary(db, project_id=mine).input_tokens == 100
    assert usage_summary(db, project_id=theirs).input_tokens == 9999


def test_an_empty_project_has_zero_totals_and_no_cost_estimate(db):
    summary = usage_summary(db, project_id=new_project(db))
    assert (summary.replies, summary.input_tokens, summary.average_latency_ms, summary.estimated_cost_micros) == (0, 0, 0, None)
    assert summary.guard_counts == {}


def test_costs_are_added_when_replies_have_estimates(db, monkeypatch):
    monkeypatch.setattr(settings, "ai_input_price_per_million_tokens", 1.0)
    monkeypatch.setattr(settings, "ai_output_price_per_million_tokens", 2.0)
    project = new_project(db)
    reply_in(db, project, input_tokens=1000, output_tokens=500)  # 1000 + 1000 = 2000
    reply_in(db, project, input_tokens=100, output_tokens=0)  # 100
    assert usage_summary(db, project_id=project).estimated_cost_micros == 2100


def test_the_totals_can_start_from_a_moment_in_time(db):
    project = new_project(db)
    old = reply_in(db, project, input_tokens=100)
    old.created_at = datetime.now(timezone.utc) - timedelta(days=10)
    reply_in(db, project, input_tokens=7)
    db.flush()
    since = datetime.now(timezone.utc) - timedelta(days=1)
    assert usage_summary(db, project_id=project, since=since).input_tokens == 7
    assert usage_summary(db, project_id=project).input_tokens == 107

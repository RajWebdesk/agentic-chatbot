"""Phase 7, step 6 (plan tasks 7.8, 7.9, 7.11, 7.12): read-only conversation, usage and AI-settings views."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.members import grant_role
from app.models import Conversation, Message, ProjectSettings, ToolCall, UsageRecord, VerifiedOrder
from app.sessions import create_session

NOW = datetime.now(timezone.utc)
SECRET = "SECRET-ARGUMENT-AND-RESULT"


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
def api(db) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def h(user) -> dict[str, str]:
    return {"X-Dev-User-Id": str(user)}


def make_project(api, db, name):
    owner, staff, outsider = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    project = uuid.UUID(api.post("/api/projects", json={"name": name}, headers=h(owner)).json()["id"])
    grant_role(db, project, staff, "staff")
    db.commit()
    return {"id": project, "base": f"/api/projects/{project}", "owner": owner, "staff": staff, "outsider": outsider}


def add_conversation(db, project, minutes_ago, first="hello there", reply="Hi! How can I help?", tools=True):
    when = NOW - timedelta(minutes=minutes_ago)
    conversation = Conversation(project_id=project, created_at=when, updated_at=when)
    db.add(conversation)
    db.flush()
    user = Message(conversation_id=conversation.id, project_id=project, role="user", content=first)
    assistant = Message(conversation_id=conversation.id, project_id=project, role="assistant", content=reply)
    db.add_all([user, assistant])
    db.flush()
    if tools:
        db.add(ToolCall(conversation_id=conversation.id, project_id=project, message_id=assistant.id, sequence=0, tool_name="search_products",
                        arguments={"query": SECRET}, ok=True, result={"data": SECRET}, duration_ms=42))
    db.flush()
    return conversation, assistant


def add_usage(db, project, conversation, message, *, age_days=0, tokens=(100, 20), guard="ok", cost=None, latency=1000, model_calls=2, tool_calls=1):
    db.add(UsageRecord(project_id=project, conversation_id=conversation.id, message_id=message.id, provider="fake", model="m", model_calls=model_calls,
                       input_tokens=tokens[0], output_tokens=tokens[1], tool_calls=tool_calls, latency_ms=latency, guard=guard,
                       estimated_cost_micros=cost, created_at=NOW - timedelta(days=age_days)))
    db.flush()


# ---------------------------------------------------------------- telling visitors apart


def test_chats_of_one_visitor_share_a_code_and_show_the_orders_they_proved(api, db):
    shop, other = make_project(api, db, "Who Shop"), make_project(api, db, "Other Shop")
    first, _ = create_session(db, shop["id"], None)
    second, _ = create_session(db, shop["id"], None)
    chats = []
    for minutes, visitor_id in ((30, first.id), (20, first.id), (10, second.id), (5, None)):
        conversation, _ = add_conversation(db, shop["id"], minutes)
        conversation.session_id = visitor_id
        chats.append(conversation)
    db.add(VerifiedOrder(session_id=first.id, project_id=shop["id"], order_number="1001"))
    db.commit()

    listed = {c["id"]: c for c in api.get(f"{shop['base']}/conversations", headers=h(shop["staff"])).json()["conversations"]}
    seen = [(listed[str(c.id)]["visitor_code"], listed[str(c.id)]["verified_orders"]) for c in chats]
    code = first.id.hex[:6].upper()
    assert seen == [(code, ["1001"]), (code, ["1001"]), (second.id.hex[:6].upper(), []), (None, [])]

    detail = api.get(f"{shop['base']}/conversations/{chats[0].id}", headers=h(shop["staff"])).json()
    assert (detail["visitor_code"], detail["verified_orders"]) == (code, ["1001"])
    assert str(first.id) not in str(detail)  # only the short code, never the session's id
    assert api.get(f"{other['base']}/conversations", headers=h(other["owner"])).json()["conversations"] == []


# ---------------------------------------------------------------- who may read


def test_every_member_may_read_and_strangers_and_anonymous_may_not(api, db):
    shop = make_project(api, db, "Insight Shop")
    conversation, _ = add_conversation(db, shop["id"], 5)
    urls = [f"{shop['base']}/conversations", f"{shop['base']}/conversations/{conversation.id}", f"{shop['base']}/usage", f"{shop['base']}/ai-config"]
    for url in urls:
        assert api.get(url, headers=h(shop["owner"])).status_code == 200, url
        assert api.get(url, headers=h(shop["staff"])).status_code == 200, url
        assert api.get(url, headers=h(shop["outsider"])).status_code == 404, url
        assert api.get(url).status_code == 401, url


# ---------------------------------------------------------------- conversations


def test_the_list_is_newest_first_with_counts_and_a_tidy_preview(api, db):
    shop = make_project(api, db, "Insight Shop")
    add_conversation(db, shop["id"], 30, first="old   question\n\nwith   spaces")
    add_conversation(db, shop["id"], 5, first="x" * 300)
    items = api.get(f"{shop['base']}/conversations", headers=h(shop["owner"])).json()["conversations"]
    assert [i["message_count"] for i in items] == [2, 2]
    assert items[0]["preview"] == "x" * 140 and items[1]["preview"] == "old question with spaces"
    assert items[0]["updated_at"] > items[1]["updated_at"]


def test_paging_walks_back_through_everything_once(api, db):
    shop = make_project(api, db, "Insight Shop")
    made = [add_conversation(db, shop["id"], minutes)[0].id for minutes in (1, 2, 3, 4, 5)]
    seen, before = [], None
    for _ in range(5):
        params = {"limit": 2, **({"before": before} if before else {})}
        page = api.get(f"{shop['base']}/conversations", params=params, headers=h(shop["owner"])).json()
        seen += [uuid.UUID(c["id"]) for c in page["conversations"]]
        before = page["next_before"]
        if before is None:
            break
    assert seen == made
    assert api.get(f"{shop['base']}/conversations?limit=0", headers=h(shop["owner"])).status_code == 422
    assert api.get(f"{shop['base']}/conversations?limit=51", headers=h(shop["owner"])).status_code == 422


def test_one_projects_conversations_never_appear_in_another(api, db):
    one, two = make_project(api, db, "One"), make_project(api, db, "Two")
    mine, _ = add_conversation(db, one["id"], 5, first="mine")
    theirs, _ = add_conversation(db, two["id"], 5, first="theirs")
    listed = api.get(f"{one['base']}/conversations", headers=h(one["owner"])).json()["conversations"]
    assert [c["preview"] for c in listed] == ["mine"]
    other = api.get(f"{one['base']}/conversations/{theirs.id}", headers=h(one["owner"]))
    missing = api.get(f"{one['base']}/conversations/{uuid.uuid4()}", headers=h(one["owner"]))
    assert other.status_code == missing.status_code == 404 and other.json() == missing.json()
    assert api.get(f"{one['base']}/conversations/{mine.id}", headers=h(one["owner"])).status_code == 200
    # the owner of Two cannot read One's conversation through One's address either
    assert api.get(f"{one['base']}/conversations/{mine.id}", headers=h(two["owner"])).status_code == 404


def test_the_detail_shows_messages_in_order_and_which_tools_ran_but_not_their_data(api, db):
    shop = make_project(api, db, "Insight Shop")
    conversation, _ = add_conversation(db, shop["id"], 5, first="do you have shoes?", reply="Yes, three pairs.")
    response = api.get(f"{shop['base']}/conversations/{conversation.id}", headers=h(shop["staff"]))
    body = response.json()
    assert [(m["role"], m["content"]) for m in body["messages"]] == [("user", "do you have shoes?"), ("assistant", "Yes, three pairs.")]
    assert body["messages"][0]["tools"] == []
    assert body["messages"][1]["tools"] == [{"tool_name": "search_products", "ok": True, "error_code": None, "duration_ms": 42}]
    assert SECRET not in response.text


# ---------------------------------------------------------------- usage


def test_usage_adds_up_only_this_project_and_this_period(api, db):
    shop, other = make_project(api, db, "Insight Shop"), make_project(api, db, "Other")
    c1, m1 = add_conversation(db, shop["id"], 5)
    c2, m2 = add_conversation(db, shop["id"], 6)
    add_usage(db, shop["id"], c1, m1, tokens=(100, 20), cost=2500, latency=1000)
    add_usage(db, shop["id"], c2, m2, tokens=(300, 40), guard="corrected", cost=500, latency=3000, model_calls=3, tool_calls=0)
    old_c, old_m = add_conversation(db, shop["id"], 5)
    add_usage(db, shop["id"], old_c, old_m, age_days=60, tokens=(999, 999))
    oc, om = add_conversation(db, other["id"], 5)
    add_usage(db, other["id"], oc, om, tokens=(7777, 7777))
    body = api.get(f"{shop['base']}/usage", headers=h(shop["owner"])).json()
    assert (body["replies"], body["conversations"], body["model_calls"], body["tool_calls"]) == (2, 2, 5, 1)
    assert (body["input_tokens"], body["output_tokens"], body["average_latency_ms"]) == (400, 60, 2000)
    assert body["estimated_cost_usd"] == pytest.approx(0.003)
    assert body["guard"] == {"ok": 1, "corrected": 1, "replaced": 0, "logged": 0, "off": 0}
    assert sum(d["replies"] for d in body["per_day"]) == 2
    wide = api.get(f"{shop['base']}/usage?days=90", headers=h(shop["owner"])).json()
    assert wide["replies"] == 3 and wide["input_tokens"] == 1399


def test_an_empty_project_has_zero_usage_and_no_made_up_cost(api, db):
    shop = make_project(api, db, "Empty")
    body = api.get(f"{shop['base']}/usage", headers=h(shop["owner"])).json()
    assert (body["replies"], body["input_tokens"], body["per_day"]) == (0, 0, [])
    assert body["average_latency_ms"] is None and body["estimated_cost_usd"] is None


@pytest.mark.parametrize("days", [0, 91, -1])
def test_a_silly_period_is_refused(api, db, days):
    shop = make_project(api, db, "Insight Shop")
    assert api.get(f"{shop['base']}/usage?days={days}", headers=h(shop["owner"])).status_code == 422


# ---------------------------------------------------------------- the AI settings in force


def test_ai_config_says_where_each_value_comes_from_and_hides_secrets(api, db, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_model", "gemini-test-model")
    monkeypatch.setattr(settings, "gemini_api_key", SecretStr("KEY-THAT-MUST-NOT-APPEAR"))
    monkeypatch.setattr(settings, "gemini_key_is_paid", False)
    monkeypatch.setattr(settings, "ai_temperature", 0.5)
    monkeypatch.setattr(settings, "ai_top_p", None)
    monkeypatch.setattr(settings, "ai_input_price_per_million_tokens", 1.23456)
    shop = make_project(api, db, "Insight Shop")
    db.add(ProjectSettings(project_id=shop["id"], ai_top_p=0.9, knowledge_top_k=7)) if db.get(ProjectSettings, shop["id"]) is None else None
    row = db.get(ProjectSettings, shop["id"])
    row.ai_top_p, row.knowledge_top_k = 0.9, 7
    db.flush()
    response = api.get(f"{shop['base']}/ai-config", headers=h(shop["staff"]))
    body = response.json()
    assert (body["provider"], body["model"], body["free_key_notice"]) == ("gemini", "gemini-test-model", True)
    assert (body["temperature"], body["temperature_source"]) == (0.5, "platform")
    assert (body["top_p"], body["top_p_source"]) == (0.9, "project")
    assert (body["knowledge_snippets"], body["knowledge_snippets_source"]) == (7, "project")
    assert (body["knowledge_cutoff"], body["knowledge_cutoff_source"]) == (settings.knowledge_min_similarity, "platform")
    assert "KEY-THAT-MUST-NOT-APPEAR" not in response.text and "1.23456" not in response.text


def test_ai_config_with_nothing_set_says_provider_default(api, db, monkeypatch):
    monkeypatch.setattr(settings, "ai_provider", "fake")
    monkeypatch.setattr(settings, "ai_temperature", None)
    shop = make_project(api, db, "Insight Shop")
    body = api.get(f"{shop['base']}/ai-config", headers=h(shop["owner"])).json()
    assert (body["model"], body["temperature"], body["temperature_source"], body["free_key_notice"]) == (None, None, "provider default", False)

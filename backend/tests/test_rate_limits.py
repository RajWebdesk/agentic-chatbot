"""Phase 8, step 3 (task 8.11; D-084): limits on messages and new sessions, counted from the database."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.fake import FakeAIService
from app.config import settings
from app.db import engine, get_db
from app.limits import BUSY_TODAY, SLOW_DOWN
from app.main import app
from app.models import ChatAttempt, Conversation, Message, VisitorSession
from app.projects import add_origin, create_project
from app.sessions import create_session

SHOP = "https://limit-shop.example.test"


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
def client(db) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_ai_service] = lambda: FakeAIService()
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def visitor(db, project_id):
    row, token = create_session(db, project_id, SHOP)
    db.commit()
    return row, {"X-Session-Token": token}


def add_old_messages(db, project_id, session_id, count, age: timedelta):
    conversation = Conversation(project_id=project_id, session_id=session_id)
    db.add(conversation)
    db.flush()
    when = datetime.now(timezone.utc) - age
    for _ in range(count):
        db.add(Message(conversation_id=conversation.id, project_id=project_id, role="user", content="hi", created_at=when))
        db.add(ChatAttempt(project_id=project_id, session_id=session_id, created_at=when))  # what the limits count
    db.commit()


def say(client, headers, text="hello"):
    return client.post("/api/chat", json={"message": text}, headers=headers)


@pytest.mark.no_auto_session
def test_a_visitor_sending_too_fast_is_slowed_down_and_nothing_is_saved(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 3)
    project = create_project(db, "Limit Shop")
    row, headers = visitor(db, project.id)
    add_old_messages(db, project.id, row.id, 3, timedelta(seconds=5))
    response = say(client, headers)
    assert response.status_code == 429
    assert response.json()["detail"] == SLOW_DOWN
    assert int(response.headers["retry-after"]) > 0
    assert db.query(Message).filter(Message.project_id == project.id).count() == 3  # the refused message was not saved


@pytest.mark.no_auto_session
def test_old_messages_do_not_count_against_the_minute(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 3)
    project = create_project(db, "Limit Shop")
    row, headers = visitor(db, project.id)
    add_old_messages(db, project.id, row.id, 5, timedelta(minutes=5))
    assert say(client, headers).status_code == 200


@pytest.mark.no_auto_session
def test_one_visitors_limit_does_not_slow_another_visitor(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 3)
    project = create_project(db, "Limit Shop")
    busy, _ = visitor(db, project.id)
    _, calm_headers = visitor(db, project.id)
    add_old_messages(db, project.id, busy.id, 3, timedelta(seconds=5))
    assert say(client, calm_headers).status_code == 200


@pytest.mark.no_auto_session
def test_the_daily_limit_per_visitor(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_day", 5)
    project = create_project(db, "Limit Shop")
    row, headers = visitor(db, project.id)
    add_old_messages(db, project.id, row.id, 5, timedelta(hours=3))
    response = say(client, headers)
    assert (response.status_code, response.json()["detail"]) == (429, BUSY_TODAY)


@pytest.mark.no_auto_session
def test_the_daily_limit_per_project_covers_all_its_visitors_but_no_other_project(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_project_day", 4)
    busy_project, quiet_project = create_project(db, "Busy Shop"), create_project(db, "Quiet Shop")
    first, _ = visitor(db, busy_project.id)
    add_old_messages(db, busy_project.id, first.id, 4, timedelta(hours=2))
    _, newcomer = visitor(db, busy_project.id)  # a different visitor of the same project is also stopped
    assert say(client, newcomer).status_code == 429
    _, other = visitor(db, quiet_project.id)  # another project is not
    assert say(client, other).status_code == 200


@pytest.mark.no_auto_session
def test_a_project_cannot_open_sessions_without_end(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_new_sessions_per_project_hour", 3)
    project = create_project(db, "Session Shop")
    add_origin(db, project.id, SHOP)
    other = create_project(db, "Other Shop")
    add_origin(db, other.id, "https://other-limit-shop.example.test")
    db.commit()
    headers = {"X-Widget-Id": project.public_widget_id, "Origin": SHOP}
    for _ in range(3):
        assert client.post("/api/session", headers=headers).status_code == 201
    refused = client.post("/api/session", headers=headers)
    assert refused.status_code == 429 and refused.json()["detail"] == BUSY_TODAY
    assert db.query(VisitorSession).filter(VisitorSession.project_id == project.id).count() == 3
    assert client.post("/api/session", headers={"X-Widget-Id": other.public_widget_id, "Origin": "https://other-limit-shop.example.test"}).status_code == 201


@pytest.mark.no_auto_session
def test_zero_turns_a_limit_off(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 0)
    project = create_project(db, "Open Shop")
    row, headers = visitor(db, project.id)
    add_old_messages(db, project.id, row.id, 50, timedelta(seconds=1))
    assert say(client, headers).status_code == 200


@pytest.mark.no_auto_session
def test_a_refusal_for_the_wrong_project_leaks_nothing(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_session_minute", 1)
    project = create_project(db, "Limit Shop")
    row, headers = visitor(db, project.id)
    add_old_messages(db, project.id, row.id, 1, timedelta(seconds=2))
    body = say(client, headers).json()
    assert set(body) == {"detail"} and str(project.id) not in str(body)
    assert uuid.UUID(int=0) != project.id


# ---------------------------------------------------------------- AI spend ceilings (Phase 10, step 4; D-088)


def add_usage(db, project_id, tokens, age=timedelta(minutes=5)):
    from app.models import UsageRecord

    conversation = Conversation(project_id=project_id)
    db.add(conversation)
    db.flush()
    message = Message(conversation_id=conversation.id, project_id=project_id, role="assistant", content="x")
    db.add(message)
    db.flush()
    db.add(UsageRecord(project_id=project_id, conversation_id=conversation.id, message_id=message.id, provider="fake", model="m",
                       model_calls=1, input_tokens=tokens, output_tokens=0, tool_calls=0, latency_ms=1, guard="off",
                       created_at=datetime.now(timezone.utc) - age, estimated_cost_micros=tokens))
    db.commit()


@pytest.mark.no_auto_session
def test_a_project_over_its_daily_ai_budget_is_told_to_wait_and_the_ai_is_not_called(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_ai_tokens_per_project_day", 1000)
    project, other = create_project(db, "Budget Shop"), create_project(db, "Quiet Shop")
    add_usage(db, project.id, 1000)
    _, headers = visitor(db, project.id)
    _, other_headers = visitor(db, other.id)
    refused = say(client, headers)
    assert refused.status_code == 429 and refused.json()["detail"] == BUSY_TODAY
    assert say(client, other_headers).status_code == 200  # another project is unaffected


@pytest.mark.no_auto_session
def test_old_usage_does_not_count_against_todays_budget(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_ai_tokens_per_project_day", 1000)
    project = create_project(db, "Yesterday Shop")
    add_usage(db, project.id, 5000, age=timedelta(days=2))
    _, headers = visitor(db, project.id)
    assert say(client, headers).status_code == 200


@pytest.mark.no_auto_session
def test_the_platform_total_stops_every_project(client, db, monkeypatch):
    from sqlalchemy import text

    before = db.execute(text("SELECT tokens FROM app_ai_usage_since(now() - interval '1 day')")).scalar_one()
    monkeypatch.setattr(settings, "limit_ai_tokens_total_day", before + 1000)
    a, b = create_project(db, "Total A"), create_project(db, "Total B")
    add_usage(db, a.id, 600)
    _, headers_b = visitor(db, b.id)
    assert say(client, headers_b).status_code == 200  # 600 of the 1000 headroom used
    add_usage(db, a.id, 600)
    refused = say(client, headers_b)
    assert refused.status_code == 429 and refused.json()["detail"] == BUSY_TODAY  # b is refused because of a's use


@pytest.mark.no_auto_session
def test_a_cost_ceiling_works_too_and_zero_means_off(client, db, monkeypatch):
    from sqlalchemy import text

    before = db.execute(text("SELECT cost_micros FROM app_ai_usage_since(now() - interval '1 day')")).scalar_one()
    project = create_project(db, "Cost Shop")
    add_usage(db, project.id, 500)
    _, headers = visitor(db, project.id)
    monkeypatch.setattr(settings, "limit_ai_cost_micros_total_day", before + 400)
    assert say(client, headers).status_code == 429
    monkeypatch.setattr(settings, "limit_ai_cost_micros_total_day", 0)
    assert say(client, headers).status_code == 200


def test_the_total_function_returns_only_totals_and_only_the_app_role_may_run_it(db):
    from sqlalchemy import text

    project = create_project(db, "Function Shop")
    add_usage(db, project.id, 777)
    row = db.execute(text("SELECT * FROM app_ai_usage_since(now() - interval '1 day')")).one()
    assert list(row._mapping) == ["tokens", "cost_micros"]
    assert db.execute(text("SELECT has_function_privilege('public', 'app_ai_usage_since(timestamptz)', 'EXECUTE')")).scalar_one() is False
    assert db.execute(text("SELECT has_function_privilege('chatbot_app', 'app_ai_usage_since(timestamptz)', 'EXECUTE')")).scalar_one() is True
    db.info.pop("rls_context", None)  # forget the project create_project just set
    db.execute(text("SELECT set_config('app.project_id', '', true)"))
    db.execute(text("SET LOCAL ROLE chatbot_app"))
    assert db.execute(text("SELECT count(*) FROM usage_records")).scalar_one() == 0  # no project context: the table shows nothing
    assert db.execute(text("SELECT tokens FROM app_ai_usage_since(now() - interval '1 day')")).scalar_one() >= 777  # but the total counts all


# ---------------------------------------------------------------- per account (security report R2)


@pytest.mark.no_auto_session
def test_an_account_over_its_daily_ai_budget_is_stopped_in_all_its_projects_only(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_ai_tokens_per_account_day", 1000)
    account, other_account = uuid.uuid4(), uuid.uuid4()
    first = create_project(db, "Account Shop 1", created_by=account)
    second = create_project(db, "Account Shop 2", created_by=account)
    stranger = create_project(db, "Stranger Shop", created_by=other_account)
    nobody = create_project(db, "Operator Shop")  # made by a script: no account, so no account budget
    add_usage(db, first.id, 1000)
    add_usage(db, nobody.id, 5000)
    for project, expected in ((second, 429), (stranger, 200), (nobody, 200)):
        _, headers = visitor(db, project.id)
        assert say(client, headers).status_code == expected, project.name

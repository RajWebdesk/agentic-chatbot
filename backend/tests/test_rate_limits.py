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
from app.models import Conversation, Message, VisitorSession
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
    add_origin(db, other.id, "https://other-limit-shop.example.test")  # a website belongs to one project only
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

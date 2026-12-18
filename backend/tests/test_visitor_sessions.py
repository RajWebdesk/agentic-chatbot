"""Phase 6, step 2 (plan tasks 6.5, 6.6, 6.13; D-073): visitor sessions, signed tokens and the trusted resolver.

These tests use the real PostgreSQL database inside a rolled-back transaction and need migration 0008. Tests that
send chat requests WITHOUT the automatic session (see conftest.py) are marked `no_auto_session`.
"""

import base64
import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ai.factory import get_ai_service
from app.ai.fake import FakeAIService
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import DEFAULT_PROJECT_ID, Conversation, Message, VisitorSession
from app.projects import add_origin, create_project, update_project
from app.sessions import (
    NOT_ALLOWED,
    NOT_CONFIGURED,
    SESSION_ENDED,
    TOUCH_EVERY,
    UNAVAILABLE,
    SessionError,
    create_session,
    make_token,
    open_session,
    read_token,
    resolve_session,
)

SHOP = "https://shop-one.example.test"
OTHER_SHOP = "https://shop-two.example.test"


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


@pytest.fixture
def shop_one(db):
    project = create_project(db, "Shop One")
    add_origin(db, project.id, SHOP)
    return project


@pytest.fixture
def shop_two(db):
    project = create_project(db, "Shop Two")
    add_origin(db, project.id, OTHER_SHOP)
    return project


def refusal(call) -> SessionError:
    with pytest.raises(SessionError) as caught:
        call()
    return caught.value


def start(client, project, origin=SHOP, **headers):
    return client.post("/api/session", headers={"X-Widget-Id": project.public_widget_id, "Origin": origin, **headers})


def chat_as(client, token, message="hello", conversation_id=None):
    payload = {"message": message, **({"conversation_id": conversation_id} if conversation_id else {})}
    return client.post("/api/chat", json=payload, headers={"X-Session-Token": token} if token else {})


def token_of(response) -> str:
    assert response.status_code == 201, response.text
    return response.json()["session_token"]


# ---------------------------------------------------------------- tokens


def test_a_token_round_trips_and_holds_only_two_ids():
    session_id, project_id = uuid.uuid4(), uuid.uuid4()
    token = make_token(session_id, project_id)
    assert read_token(token) == (session_id, project_id)
    assert len(token) < 120 and token.startswith("v1.")


def test_tokens_are_different_every_time():
    assert make_token(uuid.uuid4(), DEFAULT_PROJECT_ID) != make_token(uuid.uuid4(), DEFAULT_PROJECT_ID)


def test_a_token_with_changed_ids_is_refused():
    session_id, project_id = uuid.uuid4(), uuid.uuid4()
    version, payload, signature = make_token(session_id, project_id).split(".")
    other_payload = base64.urlsafe_b64encode(session_id.bytes + uuid.uuid4().bytes).rstrip(b"=").decode()
    assert refusal(lambda: read_token(f"{version}.{other_payload}.{signature}")) is SESSION_ENDED


@pytest.mark.parametrize(
    "mangle",
    [
        lambda t: t[:-2] + ("AA" if not t.endswith("AA") else "BB"),  # signature changed
        lambda t: t.replace("v1.", "v2.", 1),  # unknown version
        lambda t: t.rsplit(".", 1)[0],  # signature missing
        lambda t: t + ".extra",
        lambda t: "",
        lambda t: "not a token",
        lambda t: "v1..",
        lambda t: "v1.%%%.%%%",
        lambda t: "x" * 5000,
        lambda t: t.upper(),
    ],
)
def test_damaged_tokens_are_refused(mangle):
    token = make_token(uuid.uuid4(), DEFAULT_PROJECT_ID)
    assert refusal(lambda: read_token(mangle(token))) is SESSION_ENDED


def test_a_token_made_with_another_key_is_refused(monkeypatch):
    token = make_token(uuid.uuid4(), DEFAULT_PROJECT_ID)
    monkeypatch.setattr(settings, "session_signing_key", SecretStr("a-completely-different-key-0123456789abcdef"))
    assert refusal(lambda: read_token(token)) is SESSION_ENDED


@pytest.mark.parametrize("key", [None, SecretStr(""), SecretStr("too-short")])
def test_without_a_proper_key_nothing_works(monkeypatch, key):
    monkeypatch.setattr(settings, "session_signing_key", key)
    assert refusal(lambda: make_token(uuid.uuid4(), DEFAULT_PROJECT_ID)) is NOT_CONFIGURED
    assert refusal(lambda: read_token("v1.a.b")) is NOT_CONFIGURED


# ---------------------------------------------------------------- opening a session (service)


def test_an_allowed_website_gets_a_session_for_its_project(db, shop_one):
    row, token = open_session(db, shop_one.public_widget_id, "HTTPS://Shop-One.example.test/")
    assert row.project_id == shop_one.id and row.origin == SHOP
    assert read_token(token) == (row.id, shop_one.id)
    lifetime = row.expires_at - row.created_at
    assert timedelta(days=settings.session_lifetime_days) - timedelta(seconds=5) < lifetime <= timedelta(days=settings.session_lifetime_days)


def test_the_project_comes_from_the_widget_id_not_the_website(db, shop_one, shop_two):
    # shop two's website with shop one's widget id: refused, not "re-routed" to shop two
    assert refusal(lambda: open_session(db, shop_one.public_widget_id, OTHER_SHOP)) is NOT_ALLOWED


@pytest.mark.parametrize("widget_id", [None, "", "wid_does_not_exist", "x" * 65, "' OR 1=1 --"])
def test_an_unknown_or_missing_widget_id_is_refused(db, shop_one, widget_id):
    assert refusal(lambda: open_session(db, widget_id, SHOP)) is NOT_ALLOWED


@pytest.mark.parametrize("origin", [None, "", "   ", "null", "https://evil.example.test", "http://shop-one.example.test", "https://shop-one.example.test:8443", "https://shop-one.example.test/x"])
def test_a_missing_or_unlisted_website_is_refused(db, shop_one, origin):
    assert refusal(lambda: open_session(db, shop_one.public_widget_id, origin)) is NOT_ALLOWED


def test_a_refusal_is_the_same_for_every_reason_and_writes_nothing(db, shop_one):
    before = db.scalar(select(func.count()).select_from(VisitorSession))
    errors = [
        refusal(lambda: open_session(db, "wid_nope", SHOP)),
        refusal(lambda: open_session(db, shop_one.public_widget_id, "https://evil.example.test")),
        refusal(lambda: open_session(db, shop_one.public_widget_id, None)),
    ]
    assert all(e.message == NOT_ALLOWED.message and e.status == 403 for e in errors)
    assert db.scalar(select(func.count()).select_from(VisitorSession)) == before


def test_a_suspended_project_opens_no_session(db, shop_one):
    update_project(db, shop_one, status="suspended")
    assert refusal(lambda: open_session(db, shop_one.public_widget_id, SHOP)) is UNAVAILABLE
    update_project(db, shop_one, status="active")
    assert open_session(db, shop_one.public_widget_id, SHOP)[0].project_id == shop_one.id


# ---------------------------------------------------------------- resolving a token (service)


def test_the_project_comes_from_the_session_row(db, shop_one):
    row, token = create_session(db, shop_one.id, None)
    resolved = resolve_session(db, token)
    assert (resolved.project_id, resolved.session_id) == (shop_one.id, row.id)


def test_a_token_cannot_be_pointed_at_another_project(db, shop_one, shop_two):
    row, _ = create_session(db, shop_one.id, None)
    # Even a correctly SIGNED token that pairs shop one's session with shop two is refused: both ids must match one row.
    assert refusal(lambda: resolve_session(db, make_token(row.id, shop_two.id))) is SESSION_ENDED


@pytest.mark.parametrize("token", [None, "", "garbage"])
def test_no_or_bad_token_means_no_session(db, token):
    assert refusal(lambda: resolve_session(db, token)) is SESSION_ENDED


def test_a_session_nobody_created_is_refused(db):
    assert refusal(lambda: resolve_session(db, make_token(uuid.uuid4(), DEFAULT_PROJECT_ID))) is SESSION_ENDED


def test_an_expired_session_is_refused(db, shop_one):
    row, token = create_session(db, shop_one.id, None)
    row.created_at = datetime.now(timezone.utc) - timedelta(days=31)  # it must have started before it ended
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.flush()
    assert refusal(lambda: resolve_session(db, token)) is SESSION_ENDED


def test_using_a_session_after_a_while_pushes_its_end_forward(db, shop_one):
    row, token = create_session(db, shop_one.id, None)
    long_ago = datetime.now(timezone.utc) - TOUCH_EVERY - timedelta(minutes=5)
    row.last_seen_at, row.expires_at = long_ago, datetime.now(timezone.utc) + timedelta(days=1)
    db.flush()
    resolve_session(db, token)
    db.refresh(row)
    assert row.last_seen_at > long_ago + TOUCH_EVERY
    assert row.expires_at > datetime.now(timezone.utc) + timedelta(days=settings.session_lifetime_days) - timedelta(minutes=1)


def test_a_recently_used_session_is_not_written_again(db, shop_one):
    row, token = create_session(db, shop_one.id, None)
    seen = row.last_seen_at
    resolve_session(db, token)
    db.refresh(row)
    assert row.last_seen_at == seen


def test_a_suspended_project_stops_working_sessions_and_resumes(db, shop_one):
    _, token = create_session(db, shop_one.id, None)
    update_project(db, shop_one, status="suspended")
    assert refusal(lambda: resolve_session(db, token)) is UNAVAILABLE
    update_project(db, shop_one, status="active")
    assert resolve_session(db, token).project_id == shop_one.id


def test_deleting_a_project_removes_its_sessions(db, shop_one):
    row, _ = create_session(db, shop_one.id, None)
    session_id = row.id
    db.delete(shop_one)
    db.flush()
    db.expire_all()  # the database removed the rows; forget what the session remembers
    assert db.scalar(select(func.count()).select_from(VisitorSession).where(VisitorSession.id == session_id)) == 0


def test_the_database_refuses_a_session_that_ends_before_it_starts(db, shop_one):
    now = datetime.now(timezone.utc)
    db.add(VisitorSession(project_id=shop_one.id, created_at=now, last_seen_at=now, expires_at=now - timedelta(days=1)))
    with pytest.raises(IntegrityError):
        db.flush()


# ---------------------------------------------------------------- the session endpoint


@pytest.mark.no_auto_session
def test_the_endpoint_gives_a_working_token(client, shop_one):
    response = start(client, shop_one)
    assert response.status_code == 201 and set(response.json()) == {"session_token", "expires_at"}
    assert chat_as(client, token_of(response)).status_code == 200


@pytest.mark.no_auto_session
def test_the_endpoint_needs_a_widget_id_and_an_allowed_website(client, shop_one):
    assert client.post("/api/session").status_code == 403
    assert client.post("/api/session", headers={"X-Widget-Id": shop_one.public_widget_id}).status_code == 403  # no Origin
    assert client.post("/api/session", headers={"Origin": SHOP}).status_code == 403  # no widget id
    assert start(client, shop_one, origin="https://evil.example.test").status_code == 403
    assert client.post("/api/session", headers={"X-Widget-Id": "wid_unknown", "Origin": SHOP}).status_code == 403


@pytest.mark.no_auto_session
def test_the_request_body_cannot_choose_the_project(client, shop_one, shop_two):
    response = client.post(
        "/api/session",
        json={"project_id": str(shop_two.id), "widget_id": shop_two.public_widget_id},
        headers={"X-Widget-Id": shop_one.public_widget_id, "Origin": SHOP},
    )
    assert response.status_code == 201
    assert read_token(token_of(response))[1] == shop_one.id


@pytest.mark.no_auto_session
def test_a_suspended_project_answers_with_a_friendly_message(client, db, shop_one):
    token = token_of(start(client, shop_one))
    update_project(db, shop_one, status="suspended")
    new_session = start(client, shop_one)
    chat = chat_as(client, token)
    for response in (new_session, chat):
        assert response.status_code == 403 and response.json()["detail"] == UNAVAILABLE.message


@pytest.mark.no_auto_session
def test_without_a_signing_key_the_endpoints_answer_503(client, shop_one, monkeypatch):
    token = token_of(start(client, shop_one))
    monkeypatch.setattr(settings, "session_signing_key", None)
    assert start(client, shop_one).status_code == 503
    assert chat_as(client, token).status_code == 503


@pytest.mark.no_auto_session
def test_the_browser_may_send_the_two_new_headers(client):
    response = client.options(
        "/api/session",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-widget-id,x-session-token,content-type",
        },
    )
    assert response.status_code in (200, 204)  # 204 from the widget layer (D-083), 200 from the frontend layer
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "x-widget-id" in allowed and "x-session-token" in allowed


# ---------------------------------------------------------------- chat needs a session


@pytest.mark.no_auto_session
@pytest.mark.parametrize("token", [None, "", "garbage", "v1.AAAA.BBBB"])
def test_chat_without_a_valid_token_is_401_and_saves_nothing(client, db, token):
    before = db.scalar(select(func.count()).select_from(Conversation))
    assert chat_as(client, token).status_code == 401
    assert client.get(f"/api/conversations/{uuid.uuid4()}/messages", headers={"X-Session-Token": token or ""}).status_code == 401
    assert db.scalar(select(func.count()).select_from(Conversation)) == before


@pytest.mark.no_auto_session
def test_a_project_id_in_the_request_changes_nothing(client, db, shop_one, shop_two):
    token = token_of(start(client, shop_one))
    response = client.post(
        f"/api/chat?project_id={shop_two.id}", json={"message": "hi"}, headers={"X-Session-Token": token, "X-Project-Id": str(shop_two.id)}
    )
    assert response.status_code == 200
    conversation = db.get(Conversation, uuid.UUID(response.json()["conversation_id"]))
    assert conversation.project_id == shop_one.id
    assert client.post("/api/chat", json={"message": "hi", "project_id": str(shop_two.id)}, headers={"X-Session-Token": token}).status_code == 422


@pytest.mark.no_auto_session
def test_a_new_conversation_belongs_to_the_visitors_session(client, db, shop_one):
    token = token_of(start(client, shop_one))
    conversation = db.get(Conversation, uuid.UUID(chat_as(client, token).json()["conversation_id"]))
    assert conversation.session_id == read_token(token)[0]
    assert conversation.project_id == shop_one.id


# ---------------------------------------------------------------- conversations are private to their session


@pytest.mark.no_auto_session
def test_another_visitor_of_the_same_project_cannot_read_or_continue_a_conversation(client, db, shop_one):
    alice, bob = token_of(start(client, shop_one)), token_of(start(client, shop_one))
    conversation_id = chat_as(client, alice, "my private question").json()["conversation_id"]
    url = f"/api/conversations/{conversation_id}/messages"
    assert client.get(url, headers={"X-Session-Token": alice}).status_code == 200
    assert client.get(url, headers={"X-Session-Token": bob}).status_code == 404  # knowing the id is not enough
    before = db.scalar(select(func.count()).select_from(Message))
    assert chat_as(client, bob, "hijack", conversation_id).status_code == 404
    assert db.scalar(select(func.count()).select_from(Message)) == before


@pytest.mark.no_auto_session
def test_a_visitor_of_another_project_cannot_read_or_continue_a_conversation(client, shop_one, shop_two):
    alice, carol = token_of(start(client, shop_one)), token_of(start(client, shop_two, origin=OTHER_SHOP))
    conversation_id = chat_as(client, alice, "shop one question").json()["conversation_id"]
    assert client.get(f"/api/conversations/{conversation_id}/messages", headers={"X-Session-Token": carol}).status_code == 404
    assert chat_as(client, carol, "hijack", conversation_id).status_code == 404


@pytest.mark.no_auto_session
def test_a_visitor_can_continue_their_own_conversation_with_the_same_session(client, shop_one):
    token = token_of(start(client, shop_one))
    conversation_id = chat_as(client, token, "first").json()["conversation_id"]
    second = chat_as(client, token, "second", conversation_id)
    assert second.status_code == 200 and second.json()["conversation_id"] == conversation_id
    messages = client.get(f"/api/conversations/{conversation_id}/messages", headers={"X-Session-Token": token}).json()["messages"]
    assert [m["content"] for m in messages if m["role"] == "user"] == ["first", "second"]


@pytest.mark.no_auto_session
def test_old_conversations_without_a_session_cannot_be_reached(client, db, shop_one):
    token = token_of(start(client, shop_one))
    legacy = Conversation(project_id=shop_one.id)  # made before sessions existed: no session
    db.add(legacy)
    db.flush()
    assert client.get(f"/api/conversations/{legacy.id}/messages", headers={"X-Session-Token": token}).status_code == 404
    assert chat_as(client, token, "hi", str(legacy.id)).status_code == 404


def test_the_database_refuses_a_conversation_in_another_projects_session(db, shop_one, shop_two):
    row, _ = create_session(db, shop_one.id, None)
    db.add(Conversation(project_id=shop_two.id, session_id=row.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_a_conversation_without_a_session_is_still_allowed_by_the_database(db, shop_one):
    db.add(Conversation(project_id=shop_one.id))
    db.flush()  # the old development conversations are like this


def test_a_session_with_conversations_cannot_be_deleted_by_accident(db, shop_one):
    row, _ = create_session(db, shop_one.id, None)
    db.add(Conversation(project_id=shop_one.id, session_id=row.id))
    db.flush()
    with pytest.raises(IntegrityError):
        db.execute(VisitorSession.__table__.delete().where(VisitorSession.id == row.id))


# ---------------------------------------------------------------- the automatic test session (conftest)


def test_the_automatic_session_belongs_to_the_default_project(client, db):
    response = client.post("/api/chat", json={"message": "hello"})
    assert response.status_code == 200
    conversation = db.get(Conversation, uuid.UUID(response.json()["conversation_id"]))
    assert conversation.project_id == DEFAULT_PROJECT_ID and conversation.session_id == client.visitor_session_id


@pytest.mark.no_auto_session
def test_two_sessions_are_two_visitors(client, db):
    _, first = create_session(db, DEFAULT_PROJECT_ID, None)
    _, second = create_session(db, DEFAULT_PROJECT_ID, None)
    db.commit()
    conversation_id = chat_as(client, first, "private").json()["conversation_id"]
    assert client.get(f"/api/conversations/{conversation_id}/messages", headers={"X-Session-Token": second}).status_code == 404


def test_test_clients_of_one_test_are_the_same_visitor(db):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_ai_service] = lambda: FakeAIService()
    try:
        conversation_id = TestClient(app).post("/api/chat", json={"message": "mine"}).json()["conversation_id"]
        assert TestClient(app).get(f"/api/conversations/{conversation_id}/messages").status_code == 200
    finally:
        app.dependency_overrides.clear()

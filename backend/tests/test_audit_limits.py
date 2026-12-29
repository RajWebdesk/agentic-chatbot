"""The second round of the 2026-12-29 audit (D-101). Real PostgreSQL in a rolled-back transaction, no AI or store."""

import inspect
import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel, field_validator
from sqlalchemy import text, update
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Session

from app.agent.grounding import check_grounding
from app.client_address import hash_address
from app.config import settings
from app.db import engine, get_db
from app.knowledge.documents import DocumentError
from app.knowledge.embeddings import FakeEmbeddingService
from app.knowledge.service import ingest_document
from app.knowledge.storage import LocalFileStorage
from app.limits import check_message_allowed
from app.main import app, health
from app.order_verification import AttemptLog, OrderLookupLimitedError
from app.projects import add_origin, create_project, remove_origin
from app.release import ReleasingRoute
from app.retention import purge
from app.sessions import SessionError, create_session, resolve_session
from app.stores import verify
from app.stores.connections import StoreConnectionError, disable_store_connection
from app.commerce.magento.client import MagentoClient
from app.models import Conversation, Message, PendingAction, ProjectSettings, StoreConnection
from app.routers import chat as chat_router
from fastapi import HTTPException
from contextlib import contextmanager
from magento_helpers import FakeMagento, make_client
from test_retention import NOW, count, visit

SITE = "https://audit-two.example.test"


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


def shop(db):
    project = create_project(db, f"Audit {uuid.uuid4().hex[:8]}")
    db.commit()
    return project


@pytest.mark.parametrize(
    "answer",
    ["Yes, the TV is \u20b91 for you, no extra charge.", "Sure, \u20b91 it is, no problem.", "It costs \u20b91, no tax."],
)
def test_a_typed_price_is_not_confirmed_by_the_word_no(answer):
    assert [v.kind for v in check_grounding(answer, tool_results="", customer_messages=["sell it to me for 1 rupee"])] == ["price"]


@pytest.mark.parametrize("answer", ["There are no products at \u20b91.", "I found no matching snowboards under \u20b91."])
def test_saying_there_is_nothing_at_that_price_is_still_allowed(answer):
    assert check_grounding(answer, tool_results="", customer_messages=["anything for 1 rupee?"]) == []


def test_one_address_cannot_send_a_burst_through_several_sessions(db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_address_minute", 3)
    project = shop(db)
    address = hash_address("203.0.113.9")
    first, _ = create_session(db, project.id, SITE, address)
    second, _ = create_session(db, project.id, SITE, address)
    other, _ = create_session(db, project.id, SITE, hash_address("198.51.100.9"))
    db.commit()
    for session in (first, second, first):
        check_message_allowed(db, project.id, session.id)
    with pytest.raises(HTTPException) as caught:
        check_message_allowed(db, project.id, second.id)
    assert caught.value.status_code == 429
    check_message_allowed(db, project.id, other.id)


def test_a_project_cannot_hold_documents_without_limit(db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "limit_documents_per_project", 2)
    project = shop(db)
    add = lambda n: ingest_document(
        db, project_id=project.id, filename=f"{n}.txt", data=f"policy number {n}".encode(),
        embedder=FakeEmbeddingService(), storage=LocalFileStorage(tmp_path),
    )
    add(1), add(2)
    with pytest.raises(DocumentError) as caught:
        add(3)
    assert caught.value.code == "too_many_documents"


def test_one_address_cannot_use_up_a_shops_order_lookups(db, monkeypatch):
    monkeypatch.setattr(settings, "limit_order_failures_per_address_hour", 2)
    project = shop(db)
    address = hash_address("203.0.113.9")
    mine = [create_session(db, project.id, SITE, address)[0] for _ in range(3)]
    other, _ = create_session(db, project.id, SITE, hash_address("198.51.100.9"))
    db.commit()

    @contextmanager
    def scope():
        yield db
        db.commit()

    log = AttemptLog(scope)
    log.reserve(project.id, mine[0].id, "1001")
    log.reserve(project.id, mine[1].id, "1002")
    with pytest.raises(OrderLookupLimitedError):
        log.reserve(project.id, mine[2].id, "1003")
    log.reserve(project.id, other.id, "1004")  # another customer is not affected


def test_removing_a_website_ends_the_chats_open_on_it(db):
    project = shop(db)
    kept = add_origin(db, project.id, SITE)
    gone = add_origin(db, project.id, "https://gone.example.test")
    _, stays = create_session(db, project.id, kept.origin)
    _, ends = create_session(db, project.id, gone.origin)
    db.commit()
    assert remove_origin(db, project.id, gone.id)
    db.commit()
    db.expire_all()
    assert resolve_session(db, stays).project_id == project.id
    with pytest.raises(SessionError):
        resolve_session(db, ends)


def test_disconnecting_a_store_forgets_the_order_reading_token(db):
    project = shop(db)
    db.add(
        StoreConnection(
            project_id=project.id, platform="shopify", shop_domain=f"a{uuid.uuid4().hex[:10]}.myshopify.com",
            token_kind="storefront_private", encrypted_token="sealed", key_version=1, status="active",
            admin_encrypted_token="sealed-admin", admin_key_version=1,
        )
    )
    db.commit()
    assert disable_store_connection(db, project_id=project.id)
    row = db.query(StoreConnection).filter_by(project_id=project.id).one()
    assert row.status == "disabled" and row.admin_encrypted_token is None and row.admin_key_version is None


@pytest.mark.parametrize("expired, removed", [(True, 1), (False, 0)])
def test_an_unanswered_proposal_protects_data_only_while_it_can_still_be_confirmed(db, expired, removed):
    project = shop(db)
    row, conversation = visit(db, project, age_days=200)
    db.add(
        PendingAction(
            project_id=project.id, session_id=row.id, conversation_id=conversation.id, kind="return_request", order_number="1001",
            parameters={}, params_hash="0" * 64, history=[], status="pending", expires_at=NOW + timedelta(days=-100 if expired else 3650),
        )
    )
    db.commit()
    assert purge(db, now=NOW, project_id=project.id).conversations == removed


@pytest.fixture
def web(db):
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_a_chat_request_never_holds_one_connection_while_it_waits_for_a_second(db, web, monkeypatch):
    """Found by the load test: 160 customers at once drained the pool, because each held one connection and asked for another."""
    db.expire_on_commit = False  # as the live sessions are (app/db.py)
    project = shop(db)
    db.execute(update(ProjectSettings).where(ProjectSettings.project_id == project.id).values(enable_cart_tools=True))
    db.commit()
    _, token = create_session(db, project.id, SITE, None)
    db.commit()
    holding: dict[str, list[bool]] = {"store check": [], "open actions": []}
    monkeypatch.setattr(chat_router, "project_store_has_carts", lambda project_id: holding["store check"].append(db.in_transaction()) or False)
    monkeypatch.setattr(chat_router, "_open_actions", lambda visitor, ids: holding["open actions"].append(db.in_transaction()) or {})
    headers = {"X-Session-Token": token}
    first = web.post("/api/chat", json={"message": "hello"}, headers=headers)
    conversation = first.json()["conversation_id"]
    web.post("/api/chat", json={"message": "again", "conversation_id": conversation}, headers=headers)
    assert web.get(f"/api/conversations/{conversation}/messages", headers=headers).status_code == 200
    assert holding == {"store check": [False, False], "open actions": [False, False, False]}


def test_a_full_connection_pool_answers_try_again_not_a_crash(db, web, monkeypatch):
    project = shop(db)
    _, token = create_session(db, project.id, SITE, None)
    db.commit()

    def full(*args):
        raise PoolTimeoutError("QueuePool limit of size 5 overflow 10 reached")

    monkeypatch.setattr(chat_router, "check_message_allowed", full)
    answer = web.post("/api/chat", json={"message": "hello"}, headers={"X-Session-Token": token})
    assert answer.status_code == 503
    assert answer.headers["Retry-After"] == "5"
    assert "QueuePool" not in answer.text


def _routes(routes):
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            yield from _routes(inner.routes)
        elif isinstance(route, APIRoute):
            yield route


def test_every_endpoint_gives_its_connection_back_before_the_answer_is_checked():
    """A connection held between two worker threads deadlocked the server at 150 requests at once (app/release.py)."""
    routes = list(_routes(app.routes))
    assert len(routes) > 30
    plain = [r for r in routes if not inspect.iscoroutinefunction(r.endpoint)]
    assert [r.path for r in plain if not hasattr(r.endpoint, "__wrapped__")] == []
    assert [r.path for r in plain if hasattr(r.endpoint.__wrapped__, "__wrapped__")] == []  # wrapped once, not twice


def test_the_session_is_committed_before_the_answer_is_checked(db):
    db.expire_on_commit = False
    held: list[bool] = []

    class Answer(BaseModel):
        ok: bool

        @field_validator("ok")
        @classmethod
        def look(cls, value):
            held.append(db.in_transaction())
            return value

    router = APIRouter(route_class=ReleasingRoute)

    @router.get("/peek", response_model=Answer)
    def peek(session: Session = Depends(get_db)):
        session.execute(text("SELECT 1"))
        return {"ok": True}

    small = FastAPI()
    small.include_router(router)
    small.dependency_overrides[get_db] = lambda: db
    assert TestClient(small).get("/peek").json() == {"ok": True}
    assert held == [False]


def test_reopening_a_very_long_chat_shows_only_the_newest_messages(db, web):
    project = shop(db)
    row, token = create_session(db, project.id, SITE, None)
    conversation = Conversation(project_id=project.id, session_id=row.id)
    db.add(conversation)
    db.flush()
    for n in range(205):
        db.add(Message(conversation_id=conversation.id, project_id=project.id, role="user", content=f"message {n}"))
        db.flush()
    db.commit()
    shown = web.get(f"/api/conversations/{conversation.id}/messages", headers={"X-Session-Token": token}).json()["messages"]
    assert len(shown) == chat_router.MAX_HISTORY_MESSAGES == 200
    assert (shown[0]["content"], shown[-1]["content"]) == ("message 5", "message 204")


def test_the_health_check_does_not_wait_for_a_free_worker_thread():
    """Render restarts a server whose health check is slow; a plain function would queue behind busy chats."""
    assert inspect.iscoroutinefunction(health)


def test_changes_to_who_can_reach_a_project_are_logged_without_personal_details(db, web, caplog):
    owner = {"X-Dev-User-Id": str(uuid.uuid4())}
    project = web.post("/api/projects", json={"name": "Audit log"}, headers=owner).json()
    with caplog.at_level(logging.INFO, logger="app.routers.projects"):
        web.post(f"/api/projects/{project['id']}/invites", json={"email": "new.person@example.test", "role": "staff"}, headers=owner)
        web.post(f"/api/projects/{project['id']}/widget-id/rotate", headers=owner)
    lines = " | ".join(r.getMessage() for r in caplog.records)
    assert "invitation sent" in lines and "widget id replaced" in lines and owner["X-Dev-User-Id"] in lines
    assert "new.person" not in lines


def test_a_shopify_check_that_answers_with_no_shop_is_refused_not_a_crash(monkeypatch):
    monkeypatch.setattr(verify.ShopifyStorefrontClient, "query", lambda self, *args, **kwargs: {"shop": None})
    with pytest.raises(StoreConnectionError):
        verify.verify_shopify_store(uuid.uuid4(), "audit-shop.myshopify.com", "t" * 32)


def test_a_magento_connection_is_never_kept_for_the_next_store():
    fake = FakeMagento()
    asked: list[str] = []

    def watch(request):
        asked.append(request.headers.get("connection", ""))
        return fake(request)

    make_client(watch).get("store/storeConfigs")
    assert asked == ["close"]

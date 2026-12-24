"""Phase 9, step 5 (tasks 9.10 and the dashboard views; D-085): support requests, return-request review, and the merchant's
switches for the order and cart tools."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.actions import ActionService
from app.agent.loop import AgentResult
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import MockFullAdapter
from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.models import Conversation, PendingAction, SupportRequest
from app.order_verification import AttemptLog, VerifiedOrders
from app.projects import create_project
from app.sessions import create_session
from app.support import SupportService
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.permissions import ALL_TOOL_NAMES, CART_TOOL_NAMES, ORDER_TOOL_NAMES
from app.tools.schemas import ErrorCode
from tests.test_dashboard_boundaries import grant_role, h

EMAIL = "customer.one@example.test"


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
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.clear()


def scope_for(db):
    @contextmanager
    def scope():
        yield db
        db.commit()

    return scope


class Shop:
    """A project with a visitor session and the three roles of the dashboard."""

    def __init__(self, api, db, name="Request Shop"):
        self.db = db
        self.owner, self.admin, self.staff = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        self.id = uuid.UUID(api.post("/api/projects", json={"name": name}, headers=h(self.owner)).json()["id"])
        grant_role(db, self.id, self.admin, "admin")
        grant_role(db, self.id, self.staff, "staff")
        self.session, _ = create_session(db, self.id, "https://request-shop.example.test")
        db.commit()
        scope = scope_for(db)
        self.adapter = MockFullAdapter(DEFAULT_CATALOGUE)
        self.actions = ActionService(scope)
        self.context = ToolContext(
            project_id=self.id, allowed_tools=frozenset(default_registry.names), session_id=self.session.id,
            commerce_resolver=lambda project_id: self.adapter, order_attempts=AttemptLog(scope), verified=VerifiedOrders(scope),
            actions=self.actions, support=SupportService(scope),
        )

    def call(self, name, **args):
        return execute_tool(default_registry, name, args, self.context).result

    def help(self, reason="Where is my refund?"):
        return self.call("request_human_help", reason=reason)

    def confirmed_return(self):
        assert self.call("lookup_order", order_number="1001", contact=EMAIL).ok
        action_id = uuid.UUID(self.call("request_return", order_number="1001", reason="Too small").data["action_id"])
        self.actions.confirm(self.id, self.session.id, action_id, lambda project_id: self.adapter)
        return action_id


# ---------------------------------------------------------------- asking for a human


def test_a_request_for_help_is_recorded_without_any_store_or_proof(api, db):
    shop = Shop(api, db)
    result = shop.help("I was charged twice")
    assert result.ok and result.data["request_recorded"] and not result.data["already_open"]
    row = db.get(SupportRequest, uuid.UUID(result.data["request_id"]))
    assert row.status == "open" and row.reason == "I was charged twice" and row.project_id == shop.id and row.session_id == shop.session.id
    assert "promise" in result.data["note"].lower() or "do not promise" in result.data["note"].lower()


def test_the_help_tool_is_offered_to_every_project_and_needs_no_switch():
    assert "request_human_help" in ALL_TOOL_NAMES and not {"request_human_help"} & (ORDER_TOOL_NAMES | CART_TOOL_NAMES)


def test_asking_twice_the_same_way_makes_one_request(api, db):
    shop = Shop(api, db)
    first, second = shop.help("Need a person"), shop.help("Need a person")
    assert second.data["already_open"] and second.data["request_id"] == first.data["request_id"]
    assert len(db.scalars(select(SupportRequest).where(SupportRequest.project_id == shop.id)).all()) == 1


def test_one_visitor_cannot_flood_the_dashboard(api, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_support_requests_per_session_hour", 3)
    shop = Shop(api, db)
    ids = {shop.help(f"Question number {n}").data["request_id"] for n in range(8)}
    assert len(ids) == 3 and len(db.scalars(select(SupportRequest).where(SupportRequest.project_id == shop.id)).all()) == 3


def test_a_blank_or_oversized_reason_is_refused(api, db):
    shop = Shop(api, db)
    for bad in ("", "  ", "x" * 501):
        assert shop.call("request_human_help", reason=bad).error.code == ErrorCode.INVALID_ARGUMENTS
    assert shop.call("request_human_help", reason="ok reason", project_id=str(uuid.uuid4())).error.code == ErrorCode.INVALID_ARGUMENTS


def test_a_request_is_linked_to_the_conversation_in_the_reply_transaction(api, db):
    shop = Shop(api, db)
    request_id = uuid.UUID(shop.help().data["request_id"])
    conversation = Conversation(project_id=shop.id, session_id=shop.session.id)
    db.add(conversation)
    db.flush()
    SupportService(scope_for(db)).attach_conversation(shop.id, shop.session.id, [request_id], conversation.id, db)
    db.flush()
    assert db.get(SupportRequest, request_id).conversation_id == conversation.id
    other = Shop(api, db, "Other Request Shop")  # another project's session cannot claim it
    SupportService(scope_for(db)).attach_conversation(other.id, other.session.id, [request_id], uuid.uuid4(), db)
    assert db.get(SupportRequest, request_id).conversation_id == conversation.id


# ---------------------------------------------------------------- the dashboard lists


def test_every_member_sees_the_open_requests_and_nobody_else_does(api, db):
    shop, other = Shop(api, db), Shop(api, db, "Someone Else")
    shop.help("Mine to handle")
    other.help("Theirs")
    for who in (shop.owner, shop.admin, shop.staff):
        listed = api.get(f"/api/projects/{shop.id}/support-requests", headers=h(who)).json()["requests"]
        assert [r["reason"] for r in listed] == ["Mine to handle"]
    assert api.get(f"/api/projects/{shop.id}/support-requests", headers=h(other.owner)).status_code == 404  # a stranger to this shop


def test_staff_can_mark_a_request_handled_and_open_again(api, db):
    shop = Shop(api, db)
    request_id = shop.help().data["request_id"]
    url = f"/api/projects/{shop.id}/support-requests/{request_id}"
    done = api.patch(url, json={"status": "handled"}, headers=h(shop.staff)).json()
    assert done["status"] == "handled" and done["handled_at"]
    assert api.get(f"/api/projects/{shop.id}/support-requests", headers=h(shop.owner)).json()["requests"] == []
    assert len(api.get(f"/api/projects/{shop.id}/support-requests?status=handled", headers=h(shop.owner)).json()["requests"]) == 1
    assert db.get(SupportRequest, uuid.UUID(request_id)).handled_by == shop.staff
    reopened = api.patch(url, json={"status": "open"}, headers=h(shop.admin)).json()
    assert reopened["status"] == "open" and reopened["handled_at"] is None


def test_a_request_of_another_project_is_not_found_and_stays_untouched(api, db):
    shop, other = Shop(api, db), Shop(api, db, "Someone Else")
    theirs = other.help("Theirs").data["request_id"]
    response = api.patch(f"/api/projects/{shop.id}/support-requests/{theirs}", json={"status": "handled"}, headers=h(shop.owner))
    assert response.status_code == 404
    assert db.get(SupportRequest, uuid.UUID(theirs)).status == "open"


def test_bad_changes_are_refused(api, db):
    shop = Shop(api, db)
    request_id = shop.help().data["request_id"]
    url = f"/api/projects/{shop.id}/support-requests/{request_id}"
    for body in ({"status": "deleted"}, {"status": "handled", "reason": "x"}, {}):
        assert api.patch(url, json=body, headers=h(shop.owner)).status_code == 422


def test_only_customer_confirmed_return_requests_are_listed(api, db):
    shop = Shop(api, db)
    assert shop.call("lookup_order", order_number="1001", contact=EMAIL).ok
    shop.call("request_return", order_number="1001", reason="Never confirmed")  # proposed only
    url = f"/api/projects/{shop.id}/return-requests"
    assert api.get(url, headers=h(shop.staff)).json()["requests"] == []
    action_id = shop.confirmed_return()
    listed = api.get(url, headers=h(shop.staff)).json()["requests"]
    assert [(r["id"], r["order_number"], r["reason"]) for r in listed] == [(str(action_id), "1001", "Too small")]
    assert "email" not in str(listed).lower() and "phone" not in str(listed).lower()


def test_staff_review_a_return_request(api, db):
    shop, other = Shop(api, db), Shop(api, db, "Someone Else")
    action_id = shop.confirmed_return()
    url = f"/api/projects/{shop.id}/return-requests/{action_id}"
    assert api.patch(url, json={"reviewed": True}, headers=h(shop.staff)).json()["reviewed_at"]
    assert api.get(f"/api/projects/{shop.id}/return-requests", headers=h(shop.owner)).json()["requests"] == []
    assert len(api.get(f"/api/projects/{shop.id}/return-requests?status=reviewed", headers=h(shop.owner)).json()["requests"]) == 1
    db.expire_all()
    row = db.get(PendingAction, action_id)
    assert row.reviewed_by == shop.staff and row.history[-1]["event"] == "reviewed" and row.status == "executed"
    assert api.patch(f"/api/projects/{other.id}/return-requests/{action_id}", json={"reviewed": True}, headers=h(other.owner)).status_code == 404


def test_a_request_nobody_confirmed_cannot_be_marked_reviewed(api, db):
    shop = Shop(api, db)
    assert shop.call("lookup_order", order_number="1001", contact=EMAIL).ok
    action_id = shop.call("request_return", order_number="1001", reason="Not confirmed").data["action_id"]
    assert api.patch(f"/api/projects/{shop.id}/return-requests/{action_id}", json={"reviewed": True}, headers=h(shop.owner)).status_code == 404


# ---------------------------------------------------------------- the merchant's switches


def test_both_switches_start_off_for_a_new_project_and_can_be_turned_on(api, db):
    shop = Shop(api, db)
    detail = api.get(f"/api/projects/{shop.id}", headers=h(shop.staff)).json()["settings"]
    assert detail["enable_order_tools"] is False and detail["enable_cart_tools"] is False
    changed = api.patch(f"/api/projects/{shop.id}/settings", json={"enable_cart_tools": True}, headers=h(shop.admin)).json()["settings"]
    assert changed["enable_cart_tools"] is True and changed["enable_order_tools"] is False  # only what was sent changed
    assert api.patch(f"/api/projects/{shop.id}/settings", json={"enable_cart_tools": True}, headers=h(shop.staff)).status_code == 403


def test_a_switch_takes_true_or_false_only(api, db):
    shop = Shop(api, db)
    for bad in (None, "yes", 1, "true"):
        assert api.patch(f"/api/projects/{shop.id}/settings", json={"enable_order_tools": bad}, headers=h(shop.owner)).status_code == 422


def test_the_switches_decide_which_tools_the_chat_offers(api, db, monkeypatch):
    """Switch off means the tools are not offered even when the store could do them; on needs the real ability too."""
    from app.commerce import factory
    from app.routers import chat as chat_router
    from app.ai.factory import get_ai_service
    from app.ai.fake import FakeAIService

    shop = Shop(api, db)
    token = create_session(db, shop.id, None)[1]
    db.commit()
    offered = {}

    def fake_agent(ai, registry, context, *args, **kwargs):
        offered["tools"] = context.allowed_tools
        return AgentResult(text="Hello", executions=(), model_calls=1, usage=None, stopped_early=False, truncated=False)

    monkeypatch.setattr(chat_router, "run_agent", fake_agent)
    monkeypatch.setattr(chat_router, "project_store_has_carts", lambda project_id: True)  # the store CAN hold carts
    monkeypatch.setattr(chat_router, "project_allows_order_lookup", lambda db, project_id: True)  # and has the order token
    app.dependency_overrides[get_ai_service] = lambda: FakeAIService()

    def chat():
        response = api.post("/api/chat", json={"message": "hi"}, headers={"X-Session-Token": token})
        assert response.status_code == 200, response.text
        return offered["tools"]

    off = chat()
    assert not (ORDER_TOOL_NAMES | CART_TOOL_NAMES) & off and ALL_TOOL_NAMES <= off
    api.patch(f"/api/projects/{shop.id}/settings", json={"enable_cart_tools": True}, headers=h(shop.owner))
    assert CART_TOOL_NAMES <= chat() and not ORDER_TOOL_NAMES & offered["tools"]
    api.patch(f"/api/projects/{shop.id}/settings", json={"enable_order_tools": True}, headers=h(shop.owner))
    assert ORDER_TOOL_NAMES <= chat()
    monkeypatch.setattr(chat_router, "project_allows_order_lookup", lambda db, project_id: False)  # token removed: still off
    assert not ORDER_TOOL_NAMES & chat()


def test_the_saved_support_email_is_handed_over_with_the_request(api, db):
    shop = Shop(api, db)
    assert "support_email" not in shop.help("first question").data
    shop.context = replace(shop.context, support_email="help@request-shop.example.test")
    result = shop.help("second question")
    assert result.data["support_email"] == "help@request-shop.example.test"
    assert "support_email above" in result.data["note"]

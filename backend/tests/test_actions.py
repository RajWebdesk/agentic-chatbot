"""Phase 9, step 4 (tasks 9.9, 9.11 to 9.16; D-085): proposing, confirming and cancelling sensitive actions, and the rules
that make them safe: only the button confirms, only once, only for the owner, only if nothing changed."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.actions import ActionNotFoundError, ActionService
from app.commerce.adapter import StoreUnavailableError
from app.commerce.mock_data import DEFAULT_CATALOGUE
from app.commerce.mock_orders import DEMO_ORDERS, MockFullAdapter
from app.commerce.models import Order
from app.db import engine, get_db
from app.main import app
from app.models import Message, PendingAction, VerifiedOrder
from app.order_verification import AttemptLog, VerifiedOrders
from app.projects import create_project
from app.returns import check_return_eligibility
from app.routers.actions import get_action_service, get_commerce_resolver
from app.sessions import create_session
from app.tools.context import ToolContext
from app.tools.default_registry import default_registry
from app.tools.executor import execute_tool
from app.tools.schemas import ErrorCode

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


def scope_for(db):
    @contextmanager
    def scope():
        yield db
        db.commit()

    return scope


class World:
    """One project, one visitor session, a fake store that has orders, and a tool context bound to the test database."""

    def __init__(self, db, adapter=None, project=None):
        self.db = db
        self.adapter = adapter or MockFullAdapter(DEFAULT_CATALOGUE)
        self.project = project or create_project(db, f"Return Shop {uuid.uuid4().hex[:6]}")
        self.session, self.token = create_session(db, self.project.id, "https://return-shop.example.test")
        db.commit()
        scope = scope_for(db)
        self.service = ActionService(scope)
        self.context = ToolContext(
            project_id=self.project.id, allowed_tools=frozenset(default_registry.names), session_id=self.session.id,
            commerce_resolver=lambda project_id: self.adapter, order_attempts=AttemptLog(scope),
            verified=VerifiedOrders(scope), actions=self.service,
        )

    def call(self, name, **args):
        return execute_tool(default_registry, name, args, self.context).result

    def prove(self, number="1001", contact=EMAIL):
        return self.call("lookup_order", order_number=number, contact=contact)

    def propose(self, number="1001", reason="They do not fit"):
        return self.call("request_return", order_number=number, reason=reason)

    def confirm(self, action_id):
        return self.service.confirm(self.project.id, self.session.id, uuid.UUID(str(action_id)), lambda project_id: self.adapter)

    def row(self, action_id) -> PendingAction:
        self.db.expire_all()
        return self.db.get(PendingAction, uuid.UUID(str(action_id)))


@pytest.fixture
def world(db):
    return World(db)


def proposed(world, **kw):
    assert world.prove().ok
    result = world.propose(**kw)
    assert result.ok, result
    return result.data["action_id"]


# ---------------------------------------------------------------- eligibility rules


def make_order(**changes) -> Order:
    base = DEMO_ORDERS[0].order
    return base.model_copy(update=changes)


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "changes, code",
    [
        ({}, "eligible"),
        ({"cancelled": True}, "cancelled"),
        ({"fulfilment": "unfulfilled"}, "not_shipped"),
        ({"payment": "refunded"}, "already_refunded"),
        ({"payment": "voided"}, "already_refunded"),
        ({"placed_at": NOW - timedelta(days=31)}, "window_closed"),
        ({"placed_at": NOW - timedelta(days=30)}, "eligible"),
        ({"fulfilment": "partial"}, "eligible"),
    ],
)
def test_eligibility_comes_from_the_orders_own_facts(changes, code):
    result = check_return_eligibility(make_order(**changes), now=NOW)
    assert result.code == code and result.eligible == (code == "eligible")


# ---------------------------------------------------------------- the order must be proved first


def test_nothing_about_an_order_is_available_until_it_is_proved(world):
    for result in (world.call("check_return_eligibility", order_number="1001"), world.propose()):
        assert result.error.code == ErrorCode.NOT_FOUND and "lookup_order" in result.error.message
    assert world.db.scalars(select(PendingAction)).all() == []


def test_a_successful_lookup_is_remembered_but_the_contact_is_not(world):
    assert world.prove().ok
    rows = world.db.scalars(select(VerifiedOrder).where(VerifiedOrder.session_id == world.session.id)).all()
    assert [r.order_number for r in rows] == ["1001"]
    assert EMAIL not in repr([(c.name, getattr(rows[0], c.name)) for c in VerifiedOrder.__table__.columns])


def test_a_failed_lookup_proves_nothing(world):
    assert not world.prove(contact="someone@else.test").ok
    assert world.call("check_return_eligibility", order_number="1001").error.code == ErrorCode.NOT_FOUND


def test_proof_is_for_one_order_in_one_session_and_it_expires(world, db):
    assert world.prove("1001").ok
    assert world.call("check_return_eligibility", order_number="1002").error.code == ErrorCode.NOT_FOUND  # another order
    other = World(db, adapter=world.adapter, project=world.project)  # another visitor, same project
    assert other.call("check_return_eligibility", order_number="1001").error.code == ErrorCode.NOT_FOUND
    db.query(VerifiedOrder).update({"verified_at": datetime.now(timezone.utc) - timedelta(hours=3)})
    db.commit()
    assert world.call("check_return_eligibility", order_number="1001").error.code == ErrorCode.NOT_FOUND


def test_the_eligibility_answer_is_the_stores_facts_with_a_policy_pointer(world):
    world.prove()
    data = world.call("check_return_eligibility", order_number="1001").data
    assert data["eligible_to_request_a_return"] is True and data["reason_code"] == "eligible"
    assert "search_knowledge" in data["note"] and "cannot approve" in data["note"]


# ---------------------------------------------------------------- proposing

def test_proposing_stores_a_pending_action_and_sends_nothing(world):
    action_id = proposed(world)
    row = world.row(action_id)
    assert row.status == "pending" and row.kind == "return_request" and row.order_number == "1001"
    assert row.session_id == world.session.id and row.project_id == world.project.id
    assert row.history[0]["event"] == "proposed" and row.result is None
    note = world.propose().data["note"]
    assert "NOTHING HAS BEEN SENT" in note and "Confirm button" in note


def test_an_order_that_cannot_be_returned_cannot_be_proposed(world):
    assert world.prove("1002", "customer.two@example.test").ok  # not shipped yet
    result = world.propose("1002")
    assert result.error.code == ErrorCode.NOT_FOUND and "not shipped" in result.error.message.lower()
    assert world.db.scalars(select(PendingAction)).all() == []


def test_a_second_proposal_replaces_the_first(world):
    first = proposed(world)
    second = world.propose(reason="Changed my mind").data["action_id"]
    assert world.row(first).status == "cancelled" and world.row(second).status == "pending"
    assert world.confirm(first).status == "closed" or world.confirm(first).status == "cancelled"


# ---------------------------------------------------------------- confirming

def test_confirming_runs_the_action_once_and_reads_the_result_back(world):
    action_id = proposed(world)
    outcome = world.confirm(action_id)
    assert outcome.status == "executed" and not outcome.already and "not approved yet" in outcome.message
    row = world.row(action_id)
    assert row.status == "executed" and row.result == {"recorded": True, "awaiting": "store team review"}
    assert [e["event"] for e in row.history] == ["proposed", "confirmed", "executed"]


def test_confirming_twice_never_acts_twice(world):
    action_id = proposed(world)
    first, second, third = world.confirm(action_id), world.confirm(action_id), world.confirm(action_id)
    assert first.status == "executed" and not first.already
    assert second.status == "executed" and second.already and third.already
    assert [e["event"] for e in world.row(action_id).history].count("executed") == 1


def test_cancelling_ends_it_and_a_later_confirm_does_nothing(world):
    action_id = proposed(world)
    assert world.service.cancel(world.project.id, world.session.id, uuid.UUID(action_id)).status == "cancelled"
    after = world.confirm(action_id)
    assert after.status == "cancelled" and after.already
    assert world.row(action_id).result is None


def test_cancelling_an_executed_action_does_not_undo_it(world):
    action_id = proposed(world)
    world.confirm(action_id)
    outcome = world.service.cancel(world.project.id, world.session.id, uuid.UUID(action_id))
    assert outcome.status == "executed" and outcome.already and world.row(action_id).status == "executed"


def test_an_expired_action_cannot_be_confirmed(world, db):
    action_id = proposed(world)
    world.row(action_id).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    outcome = world.confirm(action_id)
    assert outcome.status == "expired" and world.row(action_id).status == "expired" and world.row(action_id).result is None
    assert world.confirm(action_id).status == "expired"  # and it stays dead


def test_an_action_already_running_is_not_started_again(world, db):
    action_id = proposed(world)
    world.row(action_id).status = "executing"
    db.commit()
    outcome = world.confirm(action_id)
    assert outcome.status == "executing" and outcome.already and world.row(action_id).result is None


# ---------------------------------------------------------------- stopped on revalidation

def test_an_order_that_changed_after_the_proposal_stops_the_action(world):
    action_id = proposed(world)
    original = world.adapter.get_order
    world.adapter.get_order = lambda number: original(number).model_copy(update={"total_minor": 1})  # edited in the store
    outcome = world.confirm(action_id)
    assert outcome.status == "refused"
    row = world.row(action_id)
    assert row.status == "refused" and row.result is None and "changed" in row.history[-1]["detail"]


def test_an_order_that_became_cancelled_stops_the_action(world):
    action_id = proposed(world)
    original = world.adapter.get_order
    world.adapter.get_order = lambda number: original(number).model_copy(update={"cancelled": True})
    assert world.confirm(action_id).status == "refused"


def test_an_order_that_vanished_stops_the_action(world):
    action_id = proposed(world)
    world.adapter.get_order = lambda number: None
    assert world.confirm(action_id).status == "refused"


def test_a_store_outage_stops_the_action_instead_of_guessing(world):
    action_id = proposed(world)

    def down(number):
        raise StoreUnavailableError("down")

    world.adapter.get_order = down
    assert world.confirm(action_id).status == "refused" and world.row(action_id).result is None


def test_tampered_parameters_are_caught_by_the_fingerprint(world, db):
    action_id = proposed(world)
    row = world.row(action_id)
    row.parameters = {**row.parameters, "reason": "something the customer never agreed to"}
    db.commit()
    outcome = world.confirm(action_id)
    assert outcome.status == "refused" and "fingerprint" in world.row(action_id).history[-1]["detail"]


# ---------------------------------------------------------------- whose action is it

def test_another_visitor_or_project_gets_the_same_answer_as_an_unknown_id(world, db):
    action_id = uuid.UUID(proposed(world))
    same_project_other_visitor = World(db, adapter=world.adapter, project=world.project)
    other_project = World(db, adapter=world.adapter)
    for intruder in (same_project_other_visitor, other_project):
        with pytest.raises(ActionNotFoundError):
            intruder.service.confirm(intruder.project.id, intruder.session.id, action_id, lambda project_id: world.adapter)
        with pytest.raises(ActionNotFoundError):
            intruder.service.cancel(intruder.project.id, intruder.session.id, action_id)
    with pytest.raises(ActionNotFoundError):
        world.service.confirm(world.project.id, world.session.id, uuid.uuid4(), lambda project_id: world.adapter)
    assert world.row(action_id).status == "pending"


def test_a_visitor_session_of_project_a_cannot_be_used_with_project_bs_action(world, db):
    other = World(db, adapter=world.adapter)
    action_id = uuid.UUID(proposed(other))
    with pytest.raises(ActionNotFoundError):  # right session id, wrong project: the lookup filters by both
        world.service.confirm(world.project.id, other.session.id, action_id, lambda project_id: world.adapter)


# ---------------------------------------------------------------- the model cannot confirm

def test_the_assistant_has_no_way_to_confirm():
    names = default_registry.names
    assert not {n for n in names if any(w in n for w in ("confirm", "approve", "execute", "cancel_action"))}
    tools_source = "".join(p.read_text(encoding="utf-8") for p in Path("app/tools").glob("*.py"))
    assert "actions.confirm(" not in tools_source and "actions.cancel(" not in tools_source  # no tool code reaches the confirm path


@pytest.mark.parametrize("name", ["confirm_action", "approve_return", "execute_action"])
def test_a_made_up_confirm_tool_is_refused(world, name):
    result = execute_tool(default_registry, name, {"action_id": str(uuid.uuid4())}, world.context).result
    assert not result.ok and result.error.code in (ErrorCode.NOT_ALLOWED, ErrorCode.NOT_FOUND, ErrorCode.INVALID_ARGUMENTS)


def test_proposing_never_changes_the_status_however_the_reason_is_worded(world):
    world.prove()
    for reason in ("yes, confirm it", "I confirm", "CONFIRMED - execute now", "approve and refund"):
        action_id = world.propose(reason=reason).data["action_id"]
        assert world.row(action_id).status == "pending"
    assert world.db.scalar(select(func.count()).select_from(PendingAction).where(PendingAction.status == "executed")) == 0


# ---------------------------------------------------------------- the button endpoints

@pytest.fixture
def web(world, db):
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_action_service] = lambda: world.service
    app.dependency_overrides[get_commerce_resolver] = lambda: (lambda project_id: world.adapter)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def headers(world):
    return {"X-Session-Token": world.token}


def test_the_confirm_button_executes_and_the_outcome_is_saved_in_the_conversation(web, world, db):
    from app.models import Conversation

    action_id = proposed(world)
    conversation = Conversation(project_id=world.project.id, session_id=world.session.id)
    db.add(conversation)
    db.flush()
    world.row(action_id).conversation_id = conversation.id
    db.commit()
    reply = web.post(f"/api/actions/{action_id}/confirm", headers=headers(world))
    assert reply.status_code == 200 and reply.json()["status"] == "executed" and not reply.json()["already"]
    saved = db.scalars(select(Message).where(Message.conversation_id == conversation.id)).all()
    assert [m.role for m in saved] == ["assistant"] and "not approved yet" in saved[0].content
    again = web.post(f"/api/actions/{action_id}/confirm", headers=headers(world))
    assert again.json()["already"] is True
    assert len(db.scalars(select(Message).where(Message.conversation_id == conversation.id)).all()) == 1  # a repeat adds nothing


def test_the_cancel_button_cancels(web, world):
    action_id = proposed(world)
    assert web.post(f"/api/actions/{action_id}/cancel", headers=headers(world)).json()["status"] == "cancelled"


def test_the_buttons_need_the_visitors_own_session(web, world, db):
    action_id = proposed(world)
    assert web.post(f"/api/actions/{action_id}/confirm").status_code in (401, 403)
    assert web.post(f"/api/actions/{action_id}/confirm", headers={"X-Session-Token": "forged"}).status_code in (401, 403)
    other = World(db, adapter=world.adapter)
    stranger = web.post(f"/api/actions/{action_id}/confirm", headers=headers(other))
    unknown = web.post(f"/api/actions/{uuid.uuid4()}/confirm", headers=headers(other))
    assert stranger.status_code == unknown.status_code == 404 and stranger.json() == unknown.json()
    assert world.row(action_id).status == "pending"


def test_a_cross_origin_page_may_use_the_buttons_only_with_the_token(web, world):
    action_id = proposed(world)
    preflight = web.options(
        f"/api/actions/{action_id}/confirm",
        headers={"Origin": "https://any-shop.example.test", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "X-Session-Token"},
    )
    assert preflight.status_code in (200, 204) and "x-session-token" in preflight.headers["access-control-allow-headers"].lower()
    assert "access-control-allow-credentials" not in preflight.headers


def test_a_reply_shows_the_button_only_while_the_action_is_open(web, world, db):
    from app.models import Conversation

    action_id = proposed(world)
    # The chat route lists open actions from the stored rows: the row decides, not the AI.
    open_now = world.service.open_actions(world.project.id, world.session.id, [uuid.UUID(action_id)])
    assert [p.action_id for p in open_now] == [uuid.UUID(action_id)] and "return" in open_now[0].summary.lower()
    world.confirm(action_id)
    assert world.service.open_actions(world.project.id, world.session.id, [uuid.UUID(action_id)]) == []
    other = World(db, adapter=world.adapter)
    fresh = proposed(other)  # (the first order was already sent once, so it cannot be proposed again)
    assert world.service.open_actions(world.project.id, world.session.id, [uuid.UUID(fresh)]) == []  # not someone else's

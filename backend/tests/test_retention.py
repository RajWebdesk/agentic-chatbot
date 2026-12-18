"""Phase 10, step 4: retention clean-up and deleting a merchant's data (app/retention.py, scripts/data_retention.py)."""

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import engine
from app.knowledge.storage import InMemoryFileStorage
from app.models import (
    Conversation,
    KnowledgeDocument,
    Message,
    OrderLookupAttempt,
    PendingAction,
    Project,
    SupportRequest,
    ToolCall,
    VerifiedOrder,
    VisitorCart,
    VisitorSession,
)
from app.projects import create_project
from app.retention import delete_project, delete_visitor_data, preview, purge
from app.sessions import create_session
from scripts import data_retention

NOW = datetime.now(timezone.utc)


def ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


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


def count(db, model, project_id) -> int:
    return db.scalar(select(func.count()).select_from(model).where(model.project_id == project_id)) or 0


def visit(db, project, *, age_days: float, expired: bool = True, tool_age: float | None = None):
    """A visitor session with one conversation (two messages, one tool call), all `age_days` old."""
    row, _ = create_session(db, project.id, "https://r.example.test")
    row.last_seen_at = ago(age_days)
    row.created_at = ago(age_days + 1)
    row.expires_at = ago(age_days - 1) if expired else NOW + timedelta(days=5)
    conversation = Conversation(project_id=project.id, session_id=row.id, created_at=ago(age_days), updated_at=ago(age_days))
    db.add(conversation)
    db.flush()
    user_message = Message(conversation_id=conversation.id, project_id=project.id, role="user", content="hi", created_at=ago(age_days))
    reply = Message(conversation_id=conversation.id, project_id=project.id, role="assistant", content="hello", created_at=ago(age_days))
    db.add_all([user_message, reply])
    db.flush()
    db.add(ToolCall(conversation_id=conversation.id, project_id=project.id, message_id=reply.id, sequence=0, tool_name="search_products",
                    arguments={}, ok=True, result={}, duration_ms=1, created_at=ago(tool_age if tool_age is not None else age_days)))
    db.add(OrderLookupAttempt(project_id=project.id, session_id=row.id, order_hash="h" * 64, ok=True, created_at=ago(age_days)))
    db.add(VisitorCart(session_id=row.id, project_id=project.id, cart_id="c1"))
    db.add(VerifiedOrder(session_id=row.id, order_number="1001", project_id=project.id))
    db.flush()
    return row, conversation


def test_old_visitor_data_is_removed_and_recent_data_stays(db):
    project = create_project(db, "Retention Shop")
    old, _ = visit(db, project, age_days=120)
    fresh, _ = visit(db, project, age_days=2, expired=False)
    counts = purge(db, now=NOW)
    assert counts.conversations == 1 and counts.sessions == 1 and counts.lookup_attempts == 1 and counts.tool_records >= 1
    db.expire_all()
    assert db.get(VisitorSession, old.id) is None
    assert db.get(VisitorSession, fresh.id) is not None
    assert count(db, Conversation, project.id) == 1 and count(db, Message, project.id) == 2
    assert count(db, VisitorCart, project.id) == 1 and count(db, VerifiedOrder, project.id) == 1  # only the fresh session's


def test_tool_records_go_sooner_than_conversations(db):
    project = create_project(db, "Tool Shop")
    _, conversation = visit(db, project, age_days=45)  # older than 30 days, younger than 90
    counts = purge(db, now=NOW)
    assert counts.tool_records == 1 and counts.conversations == 0
    assert count(db, ToolCall, project.id) == 0 and count(db, Message, project.id) == 2
    assert db.get(Conversation, conversation.id) is not None


def test_a_zero_setting_keeps_that_kind_of_data_forever(db, monkeypatch):
    monkeypatch.setattr(settings, "retention_conversation_days", 0)
    monkeypatch.setattr(settings, "retention_tool_record_days", 0)
    monkeypatch.setattr(settings, "retention_session_days", 0)
    project = create_project(db, "Forever Shop")
    visit(db, project, age_days=900)
    counts = purge(db, now=NOW)
    assert counts.as_dict() == {k: 0 for k in counts.as_dict()}
    assert count(db, Conversation, project.id) == 1 and count(db, VisitorSession, project.id) == 1


def test_an_open_support_request_protects_its_conversation_and_session_until_handled(db):
    project = create_project(db, "Support Shop")
    row, conversation = visit(db, project, age_days=200)
    request = SupportRequest(project_id=project.id, session_id=row.id, conversation_id=conversation.id, reason="help")
    db.add(request)
    db.flush()
    purge(db, now=NOW)
    db.expire_all()
    assert db.get(Conversation, conversation.id) is not None and db.get(VisitorSession, row.id) is not None
    request = db.get(SupportRequest, request.id)
    request.status, request.handled_at = "handled", ago(1)
    db.flush()
    purge(db, now=NOW)
    db.expire_all()
    assert db.get(Conversation, conversation.id) is None and db.get(VisitorSession, row.id) is None


def test_an_unreviewed_return_request_protects_its_data(db):
    project = create_project(db, "Return Shop")
    row, conversation = visit(db, project, age_days=200)
    action = PendingAction(
        project_id=project.id, session_id=row.id, conversation_id=conversation.id, kind="return", order_number="1001",
        parameters={}, params_hash="p" * 64, status="executed", history=[], expires_at=ago(150),
    )
    db.add(action)
    db.flush()
    purge(db, now=NOW)
    db.expire_all()
    assert db.get(Conversation, conversation.id) is not None
    db.get(PendingAction, action.id).reviewed_at = ago(1)
    db.flush()
    purge(db, now=NOW)
    db.expire_all()
    assert db.get(Conversation, conversation.id) is None


def test_a_live_session_is_never_removed_even_if_idle(db):
    project = create_project(db, "Live Shop")
    row, _ = create_session(db, project.id, None)
    row.last_seen_at = ago(100)  # still valid: expires in the future
    db.flush()
    assert purge(db, now=NOW).sessions == 0


def test_purge_can_be_limited_to_one_project(db):
    a, b = create_project(db, "A Shop"), create_project(db, "B Shop")
    visit(db, a, age_days=300)
    visit(db, b, age_days=300)
    purge(db, now=NOW, project_id=a.id)
    assert count(db, Conversation, a.id) == 0 and count(db, Conversation, b.id) == 1


# ---------------------------------------------------------------- deleting a merchant's data


def test_visitor_data_of_one_project_goes_and_the_project_stays(db):
    a, b = create_project(db, "Keep Shop"), create_project(db, "Other Shop")
    visit(db, a, age_days=1, expired=False)
    visit(db, b, age_days=1, expired=False)
    counts = delete_visitor_data(db, a.id)
    assert counts.conversations == 1 and counts.sessions == 1
    assert count(db, Conversation, a.id) == 0 and count(db, VisitorSession, a.id) == 0 and db.get(Project, a.id) is not None
    assert count(db, Conversation, b.id) == 1  # another merchant is untouched


def test_deleting_a_project_removes_it_and_its_files_but_not_others(db):
    a, b = create_project(db, "Gone Shop"), create_project(db, "Stay Shop")
    visit(db, a, age_days=1, expired=False)
    storage = InMemoryFileStorage()
    keys = {}
    for project in (a, b):
        document = KnowledgeDocument(project_id=project.id, filename="t.txt", title="t", kind="txt", status="ready", content_sha256="h" * 64, size_bytes=1)
        db.add(document)
        db.flush()
        document.storage_key = storage.key_for(project.id, document.id, "txt")
        storage.save(document.storage_key, b"data")
        keys[project.id] = document.storage_key
    db.flush()
    assert preview(db, a.id)["conversations"] == 1
    counts = delete_project(db, a.id, storage)
    assert counts.projects == 1 and counts.files == 1 and not counts.notes
    db.expire_all()
    assert db.get(Project, a.id) is None and db.get(Project, b.id) is not None
    assert keys[a.id] not in storage.files and keys[b.id] in storage.files


def test_a_file_that_cannot_be_deleted_is_reported(db):
    project = create_project(db, "Stuck Shop")
    document = KnowledgeDocument(project_id=project.id, filename="t.txt", title="t", kind="txt", status="ready", content_sha256="x" * 64, size_bytes=1)
    db.add(document)
    db.flush()
    document.storage_key = f"{project.id}/{document.id}.txt"
    db.flush()

    class Broken(InMemoryFileStorage):
        def delete(self, key):
            raise OSError("disk says no")

    counts = delete_project(db, project.id, Broken())
    assert counts.projects == 1 and counts.files == 0 and counts.notes


# ---------------------------------------------------------------- the operator script


@pytest.fixture
def script_db(db, monkeypatch):
    class Factory:
        def __call__(self):
            class Ctx:
                def __enter__(s):
                    return db
                def __exit__(s, *a):
                    return False
            return Ctx()
    monkeypatch.setattr(data_retention, "SessionLocal", Factory())
    monkeypatch.setattr(data_retention, "_is_limited_role", lambda _db: False)
    return db


def test_the_script_refuses_the_limited_role(db, monkeypatch, capsys):
    class Factory:
        def __call__(self):
            class Ctx:
                def __enter__(s):
                    return db
                def __exit__(s, *a):
                    return False
            return Ctx()
    monkeypatch.setattr(data_retention, "SessionLocal", Factory())
    monkeypatch.setattr(data_retention, "_is_limited_role", lambda _db: True)
    assert data_retention.main(["purge"]) == 2
    assert "limited application role" in capsys.readouterr().out


def test_a_dry_run_removes_nothing(script_db, capsys):
    project = create_project(script_db, "Dry Shop")
    visit(script_db, project, age_days=500)
    script_db.commit()  # the script rolls back a dry run: keep the test data outside that rollback
    assert data_retention.main(["purge", "--project", str(project.id), "--dry-run"]) == 0
    assert "Dry run" in capsys.readouterr().out
    script_db.expire_all()
    assert count(script_db, Conversation, project.id) == 1


def test_deleting_needs_yes(script_db, capsys):
    project = create_project(script_db, "Careful Shop")
    assert data_retention.main(["delete-project", "--project", str(project.id)]) == 0
    assert "Nothing removed" in capsys.readouterr().out
    assert script_db.get(Project, project.id) is not None
    assert data_retention.main(["visitor-data", "--project", str(uuid.uuid4()), "--yes"]) == 1  # no such project

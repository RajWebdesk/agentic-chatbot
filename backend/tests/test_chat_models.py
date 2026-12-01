"""Phase 2 tests: chat tables and the database rules that protect project isolation.

Each test runs inside a transaction that is rolled back at the end, so no test data is
left in your database.
"""

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import DEFAULT_PROJECT_ID, Conversation, Message, Project, ToolCall


@pytest.fixture
def db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()  # throws away everything the test wrote
        session.close()


def make_project(db: Session, name: str = "Other business") -> Project:
    project = Project(name=name)
    db.add(project)
    db.flush()
    return project


def make_conversation(db: Session, project_id: uuid.UUID) -> Conversation:
    conversation = Conversation(project_id=project_id)
    db.add(conversation)
    db.flush()
    return conversation


def add_message(db: Session, conversation: Conversation, role: str, content: str) -> Message:
    message = Message(
        conversation_id=conversation.id,
        project_id=conversation.project_id,
        role=role,
        content=content,
    )
    db.add(message)
    db.flush()
    return message


def test_default_project_exists(db: Session):
    project = db.get(Project, DEFAULT_PROJECT_ID)
    assert project is not None
    assert project.name == "Default project"


def test_messages_are_returned_in_the_order_written(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    add_message(db, conversation, "user", "first")
    add_message(db, conversation, "assistant", "second")
    add_message(db, conversation, "user", "third")

    rows = db.scalars(
        select(Message).where(Message.conversation_id == conversation.id).order_by(Message.id)
    ).all()
    assert [m.content for m in rows] == ["first", "second", "third"]
    assert [m.role for m in rows] == ["user", "assistant", "user"]


def test_new_conversation_defaults_to_open_with_random_id(db: Session):
    a = make_conversation(db, DEFAULT_PROJECT_ID)
    b = make_conversation(db, DEFAULT_PROJECT_ID)
    db.refresh(a)  # reload so the database-chosen default is visible
    assert a.status == "open"
    assert a.id != b.id


def test_message_cannot_claim_a_different_project_than_its_conversation(db: Session):
    """The core isolation rule, enforced by the database itself."""
    other = make_project(db)
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)

    db.add(
        Message(
            conversation_id=conversation.id,
            project_id=other.id,  # wrong project for this conversation
            role="user",
            content="sneaky",
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_conversation_needs_an_existing_project(db: Session):
    db.add(Conversation(project_id=uuid.uuid4()))
    with pytest.raises(IntegrityError):
        db.flush()


def test_message_role_must_be_user_or_assistant(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    db.add(
        Message(
            conversation_id=conversation.id,
            project_id=conversation.project_id,
            role="system",
            content="not allowed in the database yet",
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_conversation_status_must_be_open_or_closed(db: Session):
    db.add(Conversation(project_id=DEFAULT_PROJECT_ID, status="banana"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_deleting_a_conversation_deletes_its_messages(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    add_message(db, conversation, "user", "hello")
    add_message(db, conversation, "assistant", "hi")

    db.execute(delete(Conversation).where(Conversation.id == conversation.id))
    remaining = db.scalar(
        select(func.count()).select_from(Message).where(Message.conversation_id == conversation.id)
    )
    assert remaining == 0


def test_project_with_conversations_cannot_be_deleted(db: Session):
    project = make_project(db)
    make_conversation(db, project.id)

    with pytest.raises(IntegrityError):
        db.execute(delete(Project).where(Project.id == project.id))


def test_each_project_only_sees_its_own_messages(db: Session):
    other = make_project(db)
    mine = make_conversation(db, DEFAULT_PROJECT_ID)
    theirs = make_conversation(db, other.id)
    add_message(db, mine, "user", "my secret order question")
    add_message(db, theirs, "user", "their private question")

    my_rows = db.scalars(select(Message).where(Message.project_id == DEFAULT_PROJECT_ID)).all()
    their_rows = db.scalars(select(Message).where(Message.project_id == other.id)).all()

    assert [m.content for m in their_rows] == ["their private question"]
    assert "their private question" not in [m.content for m in my_rows]
    assert "my secret order question" in [m.content for m in my_rows]


# --- tool_calls ---


def make_tool_call(conversation: Conversation, message: Message, **overrides) -> ToolCall:
    values = dict(
        conversation_id=conversation.id,
        project_id=conversation.project_id,
        message_id=message.id,
        sequence=0,
        tool_name="search_products",
        arguments={"query": "shoes"},
        ok=True,
        error_code=None,
        result={"ok": True, "data": {"products": []}, "error": None},
        duration_ms=12,
    )
    values.update(overrides)
    return ToolCall(**values)


def test_tool_call_round_trips_unicode_json(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    reply = add_message(db, conversation, "assistant", "ok")
    arguments = {"query": "काले जूते 👟", "max_price": 2000}
    db.add(make_tool_call(conversation, reply, arguments=arguments))
    db.flush()

    saved = db.scalars(select(ToolCall).where(ToolCall.message_id == reply.id)).one()
    db.refresh(saved)
    assert saved.arguments == arguments


def test_tool_call_arguments_may_be_missing_or_plain_text(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    reply = add_message(db, conversation, "assistant", "ok")
    db.add(make_tool_call(conversation, reply, sequence=0, arguments=None))
    db.add(make_tool_call(conversation, reply, sequence=1, arguments="not json {"))
    db.flush()  # accepted: the AI's raw text is kept when it was not valid JSON


def test_tool_call_cannot_claim_a_different_project_than_its_message(db: Session):
    """The core isolation rule, enforced by the database itself."""
    other = make_project(db)
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    reply = add_message(db, conversation, "assistant", "ok")

    db.add(make_tool_call(conversation, reply, project_id=other.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_tool_call_cannot_point_at_a_message_of_another_conversation(db: Session):
    first = make_conversation(db, DEFAULT_PROJECT_ID)
    second = make_conversation(db, DEFAULT_PROJECT_ID)
    reply_in_first = add_message(db, first, "assistant", "ok")

    db.add(make_tool_call(second, reply_in_first))  # second conversation, first conversation's message
    with pytest.raises(IntegrityError):
        db.flush()


def test_tool_call_needs_an_existing_message(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    ghost = Message(id=999_999_999, conversation_id=conversation.id, project_id=conversation.project_id)
    db.add(make_tool_call(conversation, ghost))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.parametrize("bad", [{"duration_ms": -1}, {"sequence": -1}])
def test_tool_call_numbers_cannot_be_negative(db: Session, bad):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    reply = add_message(db, conversation, "assistant", "ok")
    db.add(make_tool_call(conversation, reply, **bad))
    with pytest.raises(IntegrityError):
        db.flush()


def test_deleting_a_conversation_deletes_its_tool_calls(db: Session):
    conversation = make_conversation(db, DEFAULT_PROJECT_ID)
    reply = add_message(db, conversation, "assistant", "ok")
    db.add(make_tool_call(conversation, reply))
    db.flush()

    db.execute(delete(Conversation).where(Conversation.id == conversation.id))
    remaining = db.scalar(
        select(func.count()).select_from(ToolCall).where(ToolCall.conversation_id == conversation.id)
    )
    assert remaining == 0

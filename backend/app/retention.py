"""How long visitor data is kept, and deleting a merchant's data on request (Phase 10, step 4; plan tasks 10.13 and 10.14).

Defaults (owner question 7 in docs/PHASE10_DESIGN.md; change with the RETENTION_* settings; 0 keeps that kind of data forever):

    conversations (with their messages and AI usage records)   90 days after the last message
    tool-run records (what each tool received and returned)     30 days
    visitor sessions, carts, verified orders, lookup attempts   30 days after the session ended

Never removed by the clean-up, however old: a conversation that still has an OPEN support request or an order action nobody has
reviewed yet (the merchant has not seen it), and the session such a conversation or request hangs from. They are removed once the
merchant has handled them and the period has passed again.

Runs across ALL projects, so it needs the owner database login (the one migrations use), not the limited application role,
which only sees one project at a time (D-086). `scripts/data_retention.py` is the operator tool; run it on a schedule.

Deleting a merchant's data (`delete_visitor_data`, `delete_project`) is a deliberate, counted, all-or-nothing operation.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, exists, func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.knowledge.storage import FileStorage
from app.models import (
    ChatAttempt,
    Conversation,
    KnowledgeDocument,
    OrderLookupAttempt,
    PendingAction,
    Project,
    SupportRequest,
    ToolCall,
    VisitorSession,
)


@dataclass
class Counts:
    tool_records: int = 0
    conversations: int = 0
    lookup_attempts: int = 0
    sessions: int = 0
    files: int = 0
    projects: int = 0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {k: v for k, v in self.__dict__.items() if k != "notes"}


def _awaiting():
    """A proposal the customer can still confirm. One that expired unanswered holds nothing back (D-101)."""
    return and_(PendingAction.status == "pending", PendingAction.expires_at > func.now())


def _unseen_by_merchant(session_column, conversation_column=None):
    """A condition: this session (or conversation) still has something the merchant has not dealt with."""
    open_support = exists().where(SupportRequest.status == "open", SupportRequest.session_id == session_column)
    unreviewed = exists().where(
        PendingAction.session_id == session_column,
        or_(_awaiting(), and_(PendingAction.status == "executed", PendingAction.reviewed_at.is_(None))),
    )
    return or_(open_support, unreviewed)


def purge(db: Session, *, now: datetime | None = None, project_id: uuid.UUID | None = None) -> Counts:
    """Delete visitor data older than the retention settings. Does not commit: the caller commits (or rolls back)."""
    now = now or datetime.now(timezone.utc)
    counts = Counts()

    def scoped(statement, column):
        return statement.where(column == project_id) if project_id is not None else statement

    if days := settings.retention_tool_record_days:
        stmt = scoped(delete(ToolCall).where(ToolCall.created_at < now - timedelta(days=days)), ToolCall.project_id)
        counts.tool_records = db.execute(stmt).rowcount

    if days := settings.retention_conversation_days:
        cutoff = now - timedelta(days=days)
        stmt = delete(Conversation).where(
            Conversation.updated_at < cutoff,
            ~exists().where(SupportRequest.conversation_id == Conversation.id, SupportRequest.status == "open"),
            ~exists().where(
                PendingAction.conversation_id == Conversation.id,
                or_(_awaiting(), and_(PendingAction.status == "executed", PendingAction.reviewed_at.is_(None))),
            ),
        )
        counts.conversations = db.execute(scoped(stmt, Conversation.project_id)).rowcount  # messages, usage, handled requests go with them

    # Rate-limit counts look back one day at most: two days is plenty. Not a setting.
    stmt = delete(ChatAttempt).where(ChatAttempt.created_at < now - timedelta(days=2))
    db.execute(scoped(stmt, ChatAttempt.project_id))

    if days := settings.retention_session_days:
        cutoff = now - timedelta(days=days)
        stmt = delete(OrderLookupAttempt).where(OrderLookupAttempt.created_at < cutoff)
        counts.lookup_attempts = db.execute(scoped(stmt, OrderLookupAttempt.project_id)).rowcount
        stmt = delete(VisitorSession).where(
            VisitorSession.expires_at < now,
            VisitorSession.last_seen_at < cutoff,
            ~exists().where(Conversation.session_id == VisitorSession.id),
            ~_unseen_by_merchant(VisitorSession.id),
        )
        counts.sessions = db.execute(scoped(stmt, VisitorSession.project_id)).rowcount  # carts, verified orders go with them
    return counts


def delete_visitor_data(db: Session, project_id: uuid.UUID) -> Counts:
    """Remove EVERYTHING visitors left in one project (conversations, sessions, carts, verified orders, requests, usage records),
    keeping the project, its settings, members, store connection and knowledge. Does not commit."""
    counts = Counts()
    counts.conversations = db.execute(delete(Conversation).where(Conversation.project_id == project_id)).rowcount
    counts.lookup_attempts = db.execute(delete(OrderLookupAttempt).where(OrderLookupAttempt.project_id == project_id)).rowcount
    counts.sessions = db.execute(delete(VisitorSession).where(VisitorSession.project_id == project_id)).rowcount
    return counts


def delete_project(db: Session, project_id: uuid.UUID, storage: FileStorage) -> Counts:
    """Remove a project and everything in it, including its uploaded files. The files are removed only AFTER the database commit,
    so a failure leaves nothing half-deleted that the database still points at. Commits."""
    keys = [k for (k,) in db.execute(select(KnowledgeDocument.storage_key).where(KnowledgeDocument.project_id == project_id)) if k]
    counts = delete_visitor_data(db, project_id)
    db.execute(delete(KnowledgeDocument).where(KnowledgeDocument.project_id == project_id))  # their pieces go with them
    counts.projects = db.execute(delete(Project).where(Project.id == project_id)).rowcount  # everything else cascades
    db.commit()
    for key in keys:
        try:
            storage.delete(key)
            counts.files += 1
        except Exception:  # a file that cannot be removed is reported, never silently kept
            counts.notes.append(f"could not delete file {key}")
    return counts


def preview(db: Session, project_id: uuid.UUID) -> dict[str, int]:
    """What `delete_project` would remove, without removing anything."""
    def count(model, column=None):
        return db.scalar(select(func.count()).select_from(model).where((column or model.project_id) == project_id)) or 0

    return {
        "conversations": count(Conversation),
        "sessions": count(VisitorSession),
        "knowledge_documents": count(KnowledgeDocument),
        "projects": count(Project, Project.id),
    }

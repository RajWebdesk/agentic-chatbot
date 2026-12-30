"""How long visitor data is kept, and deleting a merchant's data on request (Phase 10, step 4; plan tasks 10.13 and 10.14).

Defaults (owner question 7 in docs/PHASE10_DESIGN.md; change with the RETENTION_* settings; 0 keeps that kind of data forever):

    conversations (with their messages, the files customers
    sent and AI usage records)                                  90 days after the last message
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
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.knowledge.storage import FileStorage
from app.models import (
    ChatAttachment,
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
    file_keys: list[str] = field(default_factory=list)  # customers' files whose rows are gone: remove AFTER the commit

    def as_dict(self) -> dict[str, int]:
        return {k: v for k, v in self.__dict__.items() if k not in ("notes", "file_keys")}


def _has_attachments(db: Session) -> bool:
    """Migration 0021 may not be applied yet, and this tool must work either way."""
    return db.execute(text("SELECT to_regclass('chat_attachments') IS NOT NULL")).scalar_one()


def _reachable_store() -> str | None:
    """The file store this process can really delete from, or None. Deleting from the wrong one "succeeds" and removes nothing."""
    if settings.knowledge_storage == "s3" and not all(
        (settings.s3_endpoint_url, settings.s3_region, settings.s3_access_key_id, settings.s3_secret_access_key)
    ):
        return None
    return settings.knowledge_storage


def remove_files(storage_for: Callable[[], FileStorage], counts: Counts) -> None:
    """Delete the files of removed conversations. Call only AFTER the commit; a failure is reported, never silently ignored."""
    for key in counts.file_keys:
        try:
            storage_for().delete(key)
            counts.files += 1
        except Exception:  # noqa: BLE001
            counts.notes.append(f"could not delete file {key}")
    counts.file_keys = []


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
        old = [
            Conversation.updated_at < cutoff,
            ~exists().where(SupportRequest.conversation_id == Conversation.id, SupportRequest.status == "open"),
            ~exists().where(
                PendingAction.conversation_id == Conversation.id,
                or_(_awaiting(), and_(PendingAction.status == "executed", PendingAction.reviewed_at.is_(None))),
            ),
        ]
        if _has_attachments(db):
            elsewhere = ChatAttachment.stored_in != (_reachable_store() or "")
            unreachable = exists().where(ChatAttachment.conversation_id == Conversation.id, elsewhere)
            kept = db.scalar(scoped(select(func.count()).select_from(Conversation).where(*old, unreachable), Conversation.project_id))
            if kept:
                counts.notes.append(
                    f"{kept} old conversations with files were kept: this tool is not set up for the store their files are in "
                    "(give it the same KNOWLEDGE_STORAGE and S3_* settings as the web server)"
                )
            old.append(~unreachable)
            # Locked, so a file cannot arrive between reading the keys and removing the conversations.
            doomed = db.scalars(scoped(select(Conversation.id).where(*old), Conversation.project_id).with_for_update()).all()
            counts.file_keys = list(db.scalars(select(ChatAttachment.storage_key).where(ChatAttachment.conversation_id.in_(doomed))))
            old = [Conversation.id.in_(doomed)]
        stmt = delete(Conversation).where(*old)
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
    keeping the project, its settings, members, store connection and knowledge. Does not commit: after committing, call
    `remove_files` for the files customers sent."""
    counts = Counts()
    if _has_attachments(db):
        files = db.execute(select(ChatAttachment.storage_key, ChatAttachment.stored_in).where(ChatAttachment.project_id == project_id)).all()
        counts.file_keys = [key for key, stored_in in files if stored_in == _reachable_store()]
        if left := len(files) - len(counts.file_keys):
            counts.notes.append(f"{left} customer files are in a store this tool is not set up for: remove the folder attachments/{project_id} there")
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
    counts.file_keys += keys
    remove_files(lambda: storage, counts)
    return counts


def preview(db: Session, project_id: uuid.UUID) -> dict[str, int]:
    """What `delete_project` would remove, without removing anything."""
    def count(model, column=None):
        return db.scalar(select(func.count()).select_from(model).where((column or model.project_id) == project_id)) or 0

    files = {"customer_files": count(ChatAttachment)} if _has_attachments(db) else {}
    return {
        **files,
        "conversations": count(Conversation),
        "sessions": count(VisitorSession),
        "knowledge_documents": count(KnowledgeDocument),
        "projects": count(Project, Project.id),
    }

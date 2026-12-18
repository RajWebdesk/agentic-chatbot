"""Asking for a human (Phase 9, task 9.10; docs/PHASE9_DESIGN.md sections 5 and 8).

The assistant's `request_human_help` tool records a support request for the project's team. It is the one tool that needs no
store and no proof of identity, because it only writes our own data: a short reason and the visitor session. The team sees it
in the dashboard (no email is sent yet). A visitor can hold at most a few open requests at a time, so it cannot be used to
flood the dashboard.
"""

import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.config import settings
from app import rls
from app.models import SupportRequest

MAX_REASON_CHARS = 500


@contextmanager
def _default_scope() -> Iterator[Session]:
    from app.db import SessionLocal

    with SessionLocal() as db:
        yield db
        db.commit()


@dataclass(frozen=True)
class SupportTicket:
    request_id: uuid.UUID
    already_open: bool  # True when the visitor's earlier open request was reused instead of making another


class SupportService:
    def __init__(self, scope: Callable[[], AbstractContextManager[Session]] = _default_scope) -> None:
        self._scope = scope

    def request_help(self, project_id: uuid.UUID, session_id: uuid.UUID, reason: str) -> SupportTicket:
        text = reason.strip()[:MAX_REASON_CHARS]
        since = datetime.now(timezone.utc) - timedelta(hours=1)
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            recent = db.scalars(
                select(SupportRequest)
                .where(SupportRequest.project_id == project_id, SupportRequest.session_id == session_id, SupportRequest.created_at >= since)
                .order_by(SupportRequest.created_at.desc())
            ).all()
            limit = settings.limit_support_requests_per_session_hour
            # At the cap (or an identical request already open): hand back the latest one instead of adding another.
            if recent and ((limit and len(recent) >= limit) or any(r.status == "open" and r.reason == text for r in recent)):
                return SupportTicket(recent[0].id, True)
            row = SupportRequest(project_id=project_id, session_id=session_id, reason=text)
            db.add(row)
            db.flush()
            return SupportTicket(row.id, False)

    def attach_conversation(self, project_id: uuid.UUID, session_id: uuid.UUID, ids: list[uuid.UUID], conversation_id: uuid.UUID, db: Session) -> None:
        """Link requests made during a turn to the conversation, in the caller's transaction (saved together with the reply)."""
        if ids:
            db.execute(
                update(SupportRequest)
                .where(SupportRequest.id.in_(ids), SupportRequest.project_id == project_id, SupportRequest.session_id == session_id)
                .values(conversation_id=conversation_id)
            )

    def count_open(self, project_id: uuid.UUID) -> int:
        with self._scope() as db:
            rls.use(db, project_id=project_id)
            return db.scalar(select(func.count()).select_from(SupportRequest).where(SupportRequest.project_id == project_id, SupportRequest.status == "open")) or 0

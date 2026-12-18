"""Rate limits for the public chat (Phase 8, task 8.11; decision D-084).

Four limits, all counted from rows the application already saves (no new table, no memory kept between requests):

  * messages per visitor session per minute and per day: stops one visitor, or a script holding one token, from flooding;
  * messages per project per day: caps what one website can spend on the AI, however many sessions it uses;
  * new sessions per project per hour: stops a script from creating endless sessions to get around the per-session limits.

Honest limits of this design: it is per session and per project, not per IP address (the backend does not store addresses,
and behind a proxy it would see the proxy's). Messages are counted when their reply is saved, so a burst of requests sent
at the very same moment can slip past by the number in flight. A limit of 0 turns that limit off.
"""

from datetime import datetime, timedelta, timezone
import uuid

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Conversation, Message, VisitorSession

SLOW_DOWN = "You are sending messages too quickly. Please wait a moment and try again."
BUSY_TODAY = "This assistant has reached its limit for now. Please try again later."


def _too_many(message: str, wait_seconds: int) -> HTTPException:
    return HTTPException(status_code=429, detail=message, headers={"Retry-After": str(wait_seconds)})


def _since(**delta) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**delta)


def _user_messages(db: Session, project_id: uuid.UUID, since: datetime, session_id: uuid.UUID | None = None) -> int:
    query = select(func.count()).select_from(Message).where(
        Message.project_id == project_id, Message.role == "user", Message.created_at >= since
    )
    if session_id is not None:
        query = query.join(Conversation, Conversation.id == Message.conversation_id).where(Conversation.session_id == session_id)
    return db.scalar(query) or 0


def check_message_allowed(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Raise 429 if this visitor or this project has sent too many messages. Call BEFORE the AI is asked."""
    if (limit := settings.limit_messages_per_session_minute) and _user_messages(db, project_id, _since(minutes=1), session_id) >= limit:
        raise _too_many(SLOW_DOWN, 30)
    if (limit := settings.limit_messages_per_session_day) and _user_messages(db, project_id, _since(days=1), session_id) >= limit:
        raise _too_many(BUSY_TODAY, 3600)
    if (limit := settings.limit_messages_per_project_day) and _user_messages(db, project_id, _since(days=1)) >= limit:
        raise _too_many(BUSY_TODAY, 3600)


def check_session_allowed(db: Session, project_id: uuid.UUID) -> None:
    """Raise 429 if this project has opened too many new sessions in the last hour."""
    limit = settings.limit_new_sessions_per_project_hour
    if not limit:
        return
    made = db.scalar(
        select(func.count()).select_from(VisitorSession).where(
            VisitorSession.project_id == project_id, VisitorSession.created_at >= _since(hours=1)
        )
    )
    if (made or 0) >= limit:
        raise _too_many(BUSY_TODAY, 600)

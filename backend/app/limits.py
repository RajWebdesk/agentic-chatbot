"""Rate limits for the public chat (Phase 8, task 8.11; decision D-084).

Four limits, all counted from rows the application already saves (no new table, no memory kept between requests):

  * messages per visitor session per minute and per day: stops one visitor, or a script holding one token, from flooding;
  * messages per project per day: caps what one website can spend on the AI, however many sessions it uses;
  * new sessions per project per hour: stops a script from creating endless sessions to get around the per-session limits.

Honest limits of this design: it is per session and per project, plus per network address from a keyed hash (Phase 10, step 3;
app/client_address.py; the address itself is never stored). Messages are counted when their reply is saved, so a burst of requests sent
at the very same moment can slip past by the number in flight. A limit of 0 turns that limit off.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Conversation, Message, UsageRecord, VisitorSession
from app.moderation import MASK

logger = logging.getLogger(__name__)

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


def _address_messages(db: Session, project_id: uuid.UUID, address: str, since: datetime) -> int:
    return db.scalar(
        select(func.count()).select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .join(VisitorSession, VisitorSession.id == Conversation.session_id)
        .where(Message.project_id == project_id, Message.role == "user", Message.created_at >= since, VisitorSession.client_hash == address)
    ) or 0


def check_abuse_pause(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Raise 429 while a visitor is paused for abusive language (D-091). Counted from the saved (already masked) messages."""
    if not (strikes := settings.abuse_strikes):
        return
    window, pause = timedelta(minutes=settings.abuse_window_minutes), timedelta(minutes=settings.abuse_timeout_minutes)
    times = db.scalars(
        select(Message.created_at)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.project_id == project_id, Message.role == "user", Conversation.session_id == session_id,
            Message.content.contains(MASK, autoescape=True), Message.created_at >= datetime.now(timezone.utc) - window - pause,
        )
        .order_by(Message.created_at.desc())
        .limit(strikes)
    ).all()
    if len(times) < strikes or times[0] - times[-1] > window:
        return
    left = times[0] + pause - datetime.now(timezone.utc)
    if left.total_seconds() > 0:
        minutes = max(1, -(-int(left.total_seconds()) // 60))
        raise _too_many(
            f"The chat is paused because of abusive language. Please try again in about {minutes} minute{'s' if minutes > 1 else ''}.",
            max(1, int(left.total_seconds())),
        )


def check_ai_budget(db: Session, project_id: uuid.UUID) -> None:
    """Raise 429 if this project, or the whole platform, has used its AI budget for the last 24 hours (Phase 10, step 4; D-088).

    The total comes from a database function that adds up every project without exposing any row (migration 0019), because the
    application role sees one project at a time. Reaching a ceiling is logged by name so monitoring can alert on it.
    """
    since = _since(days=1)
    if limit := settings.limit_ai_tokens_per_project_day:
        used = db.scalar(
            select(func.coalesce(func.sum(UsageRecord.input_tokens + UsageRecord.output_tokens), 0)).where(
                UsageRecord.project_id == project_id, UsageRecord.created_at >= since
            )
        )
        if (used or 0) >= limit:
            logger.warning("ai ceiling reached (scope=project, project=%s)", project_id)
            raise _too_many(BUSY_TODAY, 3600)
    token_limit, cost_limit = settings.limit_ai_tokens_total_day, settings.limit_ai_cost_micros_total_day
    if token_limit or cost_limit:
        tokens, cost = db.execute(text("SELECT tokens, cost_micros FROM app_ai_usage_since(:since)"), {"since": since}).one()
        if (token_limit and tokens >= token_limit) or (cost_limit and cost >= cost_limit):
            logger.warning("ai ceiling reached (scope=total)")
            raise _too_many(BUSY_TODAY, 3600)


def check_message_allowed(db: Session, project_id: uuid.UUID, session_id: uuid.UUID) -> None:
    """Raise 429 if this visitor or this project has sent too many messages. Call BEFORE the AI is asked."""
    check_abuse_pause(db, project_id, session_id)
    if (limit := settings.limit_messages_per_session_minute) and _user_messages(db, project_id, _since(minutes=1), session_id) >= limit:
        raise _too_many(SLOW_DOWN, 30)
    if (limit := settings.limit_messages_per_session_day) and _user_messages(db, project_id, _since(days=1), session_id) >= limit:
        raise _too_many(BUSY_TODAY, 3600)
    if (limit := settings.limit_messages_per_project_day) and _user_messages(db, project_id, _since(days=1)) >= limit:
        raise _too_many(BUSY_TODAY, 3600)
    check_ai_budget(db, project_id)
    if limit := settings.limit_messages_per_address_day:
        address = db.scalar(select(VisitorSession.client_hash).where(VisitorSession.id == session_id, VisitorSession.project_id == project_id))
        if address and _address_messages(db, project_id, address, _since(days=1)) >= limit:
            raise _too_many(BUSY_TODAY, 3600)


def check_session_allowed(db: Session, project_id: uuid.UUID, client_hash: str | None = None) -> None:
    """Raise 429 if this project, or this network address within it, has opened too many new sessions in the last hour."""
    if client_hash and (limit := settings.limit_new_sessions_per_address_hour):
        count = db.scalar(
            select(func.count()).select_from(VisitorSession).where(
                VisitorSession.project_id == project_id, VisitorSession.client_hash == client_hash, VisitorSession.created_at >= _since(hours=1)
            )
        )
        if (count or 0) >= limit:
            raise _too_many(BUSY_TODAY, 600)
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
